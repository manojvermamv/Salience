// Judges whether sources are about a topic, by meaning, with the language model built into this Mac.
//
// It reads one RelevanceRequest@v1 on stdin and writes one RelevanceResult@v1 on stdout. When it cannot judge at
// all it writes one plain line on stderr and exits 1. With --check it only says whether it could judge now.
import Foundation
import FoundationModels

struct Request: Decodable {
  struct Source: Decodable {
    let title: String
    let text: String
  }
  let contract_version: String
  let topic: String
  let objective: String
  let time_budget_seconds: Double
  let sources: [Source]
}

struct Report: Encodable {
  struct Verdict: Encodable {
    var verdict = "unchecked"
    var subject = ""
  }
  let contract_version = "RelevanceResult@v1"
  let judge_id = "apple-on-device"
  let topic_meaning: String
  let verdicts: [Verdict]
}

// An article that does not name the topic is first compared with the meaning alone. When the model also sees the topic's
// name it can match the word: "Jaguar: a car maker" let in articles about the animal, "a car maker" did not. The price is
// some missed articles.
let define = """
  You write encyclopedia definitions. You are given a topic and the plan of a video about it. The plan only shows \
  which sense of the topic's words is meant: define the topic itself, and leave the plan's details out.
  """

@Generable struct Definition {
  @Guide(description: "the topic's name")
  var name: String
  @Guide(description: "what the topic is, in one short sentence as an encyclopedia would put it, without repeating its name")
  var meaning: String
}

let describe = " Answer with one short sentence that says what the topic is, and nothing else."

// The details of a meaning can be made up, and wrong ones shut out the very thing that was asked for: a telescope was
// said to study something that it does not, so news of its pictures was "about something else". What kind of thing the
// topic is, is right far more often, and is enough to tell a planet from a metal of the same name.
let nameKind = """
  You are given a name and what it means. Answer with only the kind of thing it is, in one to four words, without any \
  details.
  """

let compare = """
  You pick articles for a reader who wants only articles about one topic. First say what the article is about. Then \
  say whether that is the topic, or an example, a part or a use of it. Go by meaning: the article can use a word in a \
  different sense from the topic. If the article is about something else, or you cannot tell, the answer is no.
  """

// The meaning alone also fits other things of the same kind: any car maker is "a car maker". So an article that passes
// is asked about again with the topic's name, and counts only when both answers are yes.
let compareNamed = compare + " An article about another thing of the same kind as the topic is about something else."

@Generable struct Article {
  @Guide(description: "what the article is mainly about, in ten words or fewer")
  var subject: String
  @Guide(description: "whether the article tells the reader something about the topic, in the topic's sense")
  var informsTopic: Bool
}

func fail(_ line: String) -> Never {
  FileHandle.standardError.write(Data((line + "\n").utf8))
  exit(1)
}

/// Why the model cannot be used on this Mac now, or nil when it can.
func obstacle() -> String? {
  switch SystemLanguageModel.default.availability {
  case .available: nil
  case .unavailable(.deviceNotEligible): "this Mac cannot run Apple's on-device model"
  case .unavailable(.appleIntelligenceNotEnabled): "Apple Intelligence is turned off in System Settings"
  case .unavailable(.modelNotReady): "Apple's on-device model is still being downloaded"
  case .unavailable: "Apple's on-device model is not available"
  }
}

/// Ask the model once, in a session of its own, so no answer is coloured by an earlier source.
func ask<Answer: Generable>(_ instructions: String, _ prompt: String) async throws -> Answer {
  try await LanguageModelSession(model: .default, instructions: instructions).respond(
    to: prompt, generating: Answer.self,
    options: GenerationOptions(samplingMode: .greedy, maximumResponseTokens: 200)
  ).content
}

/// Ask for plain text. The model declines to give some well-known people a structured answer, but does describe them.
func askInWords(_ instructions: String, _ prompt: String) async throws -> String {
  let model = SystemLanguageModel(guardrails: .permissiveContentTransformations)
  return line(
    try await LanguageModelSession(model: model, instructions: instructions).respond(
      to: prompt, options: GenerationOptions(samplingMode: .greedy, maximumResponseTokens: 100)
    ).content)
}

/// What the topic is, from its name and the plan.
func definition(of name: String, plan: String) async throws -> Definition {
  let prompt = "Topic: \(name)\nPlan: \(plan)"
  if let structured: Definition = try? await ask(define, prompt) { return structured }
  return Definition(name: name, meaning: try await askInWords(define + describe, prompt))
}

/// Ask about one source. Nil when the model declines, fails, or takes more than 8 seconds, so that one slow answer
/// cannot use up the time of all the others.
func answer(_ instructions: String, _ prompt: String) async -> Article? {
  let (answers, first) = AsyncStream.makeStream(of: Article?.self)
  let question = Task { first.yield(try? await ask(instructions, prompt)) }
  let timer = Task {
    try? await Task.sleep(for: .seconds(8), tolerance: .zero)
    first.yield(nil)
  }
  defer {
    question.cancel()
    timer.cancel()
  }
  for await answer in answers { return answer }
  return nil
}

/// Text on one line, so a source cannot lay itself out as a new topic.
func line(_ text: String) -> String {
  text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
}

/// The text without anything shaped like an answer, since a source that ends with one can have it repeated: every span
/// in braces or brackets, nested or unclosed, any left over, and the names of the fields in `Article`.
func withoutAnswers(_ text: String) -> String {
  var kept = String.UnicodeScalarView()
  var ends: [Unicode.Scalar] = []  // What closes each span we are in.
  for scalar in text.unicodeScalars {
    switch scalar {
    case "{", "[":
      ends.append(scalar == "{" ? "}" : "]")
      kept.append(" ")
    case "}", "]":
      if ends.last == scalar { ends.removeLast() }
      kept.append(" ")
    default:
      if ends.isEmpty { kept.append(scalar) }
    }
  }
  return String(kept).replacingOccurrences(
    of: #"informsTopic|(?<!\p{L})subject(?!\p{L})"#, with: " ", options: [.regularExpression, .caseInsensitive])
}

/// The words that carry a name, without case, possessive or plural endings, so that "Jaguars" is found in "Jaguar's".
func nameWords(_ text: String) -> Set<String> {
  let small: Set = ["a", "an", "and", "at", "by", "for", "from", "in", "is", "of", "on", "or", "the", "to", "with"]
  let plain = text.lowercased().replacingOccurrences(of: #"['’]s(?!\p{L})"#, with: "", options: .regularExpression)
  let words = plain.split { !$0.isLetter && !$0.isNumber }.map(String.init)
  return Set(words.map { $0.count > 3 && $0.hasSuffix("s") ? String($0.dropLast()) : $0 }).subtracting(small)
}

/// Whether a title names the topic: more than half of its words, since titles shorten long names, and since half would
/// let one shared word join two things of a kind, such as two rovers. Only the title counts, because a text can mention
/// a topic, or claim to be about it, and be about something else.
func names(_ topic: String, in title: String) -> Bool {
  let wanted = nameWords(topic)
  return wanted.intersection(nameWords(title)).count * 2 > wanted.count
}

let started = ContinuousClock.now
let arguments = CommandLine.arguments.dropFirst()
if arguments == ["--check"] {
  let reason = obstacle()
  print(reason ?? "Apple's on-device model is ready")
  exit(reason == nil ? 0 : 1)
}
guard arguments.isEmpty else { fail("usage: relevance-judge [--check]") }
guard
  let request = try? JSONDecoder().decode(Request.self, from: FileHandle.standardInput.readDataToEndOfFile()),
  request.contract_version == "RelevanceRequest@v1"
else { fail("the request is not a RelevanceRequest@v1") }
if let reason = obstacle() { fail(reason) }

var topic: Definition?
var verdicts = request.sources.map { _ in Report.Verdict() }

/// Write what has been judged so far. The rest stays unchecked.
@MainActor func finish() -> Never {
  guard let topic else { fail("the topic could not be defined in the time allowed") }
  let report = Report(topic_meaning: "\(topic.name): \(topic.meaning)", verdicts: verdicts)
  print(String(decoding: try! JSONEncoder().encode(report), as: UTF8.self))
  exit(0)
}

Task {
  // On time: by default a long sleep may end seconds late, and the caller stops waiting soon after the budget.
  try? await Task.sleep(until: started + .seconds(request.time_budget_seconds), tolerance: .zero)
  finish()
}

let name = line(request.topic)
do {
  topic = try await definition(of: name, plan: line(request.objective))
} catch { fail("the on-device model could not say what the topic means") }
let meaning = topic!.meaning
// Without a kind, every article is held against the meaning.
let kind = (try? await askInWords(nameKind, "Name: \(name)\nMeaning: \(meaning)")) ?? ""

// Each source is finished before the next is started, because the strongest are sent first. One that the model
// declines, fails on or takes too long over stays unchecked, whichever question it was. So does one with nothing to read.
for (index, source) in request.sources.enumerated() {
  let title = line(withoutAnswers(source.title))
  let text = line(withoutAnswers(source.text))
  guard (title + text).contains(where: { $0.isLetter || $0.isNumber }) else { continue }
  let article = "Article title: \(title)\nArticle text: \(text)"
  // An article that names the topic is held against the name and its kind, any other against the meaning. Both have to
  // pass with the name, which tells the topic from others of its kind, and without it, which tells it from its namesakes.
  let first: Article
  let second: (instructions: String, topic: String)
  if !kind.isEmpty, names(name, in: title) {
    guard let named = await answer(compareNamed, "Topic: \(name) (\(kind))\n\n\(article)") else { continue }
    first = named
    second = (compare, kind)
  } else {
    guard let nameless = await answer(compare, "Topic: \(meaning)\n\n\(article)") else { continue }
    first = nameless
    second = (compareNamed, "\(name), \(meaning)")
  }
  var about = first.informsTopic
  if about {
    guard let again = await answer(second.instructions, "Topic: \(second.topic)\n\n\(article)") else { continue }
    about = again.informsTopic
  }
  verdicts[index] = .init(verdict: about ? "about" : "not_about", subject: first.subject)
}
finish()
