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
  /// What the owner calls the program that the video is for. Callers from before this field leave it out.
  let program: String?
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
  You write encyclopedia definitions. You are given a topic, the plan of a video about it and the name of the video \
  series. Many words are also the name of a company, a person, a place or a product. Choose the sense that fits the \
  series and the plan, and define that. The plan may show only a small part of it: say what the whole thing is, and \
  leave the plan's details out.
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
// topic is, is right far more often, and is enough to tell a planet from a metal of the same name. The owner's plan
// decides the sense once, in the meaning that the kind is taken from. Shown beside each article, it made the model
// refuse half of the articles about the topic, for not fitting the plan.
let nameKind = """
  You are given a name and what it means. Answer with only the kind of thing it is, in one to four words, without any \
  details. For a country, a city or another place, add where it lies, such as: a city in Kenya.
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

/// The answer to a question, or nil when the model declines, fails, or takes more than 8 seconds, so that one slow
/// answer cannot use up the time of all the others.
func inTime<Answer: Sendable>(_ ask: @escaping @Sendable () async throws -> Answer) async -> Answer? {
  let (answers, first) = AsyncStream.makeStream(of: Answer?.self)
  let question = Task { first.yield(try? await ask()) }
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

/// Ask about one source.
func answer(_ instructions: String, _ prompt: String) async -> Article? {
  await inTime { try await ask(instructions, prompt) }
}

/// What the topic is, from its name and the owner's own words: the plan and what the program is called.
func definition(of name: String, plan: String, program: String) async -> Definition? {
  let prompt = (program.isEmpty ? "" : "Name of the video series: \(program)\n") + "Plan: \(plan)\nTopic: \(name)"
  if let structured: Definition = await inTime({ try await ask(define, prompt) }) { return structured }
  guard let words = await inTime({ try await askInWords(define + describe, prompt) }) else { return nil }
  return Definition(name: name, meaning: words)
}

/// What kind of thing the topic is, or nil when the answer is no kind: a sentence may be a refusal.
func kind(of name: String, meaning: String) async -> String? {
  let answer = await inTime { try await askInWords(nameKind, "Name: \(name)\nMeaning: \(meaning)") }
  guard let answer, (1...6).contains(answer.split(separator: " ").count) else { return nil }
  return answer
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

/// The words of a text without case, accents, possessive or plural endings, so that "Jaguars" is found in "Jaguar's".
func plainWords(_ text: String) -> [String] {
  let plain = text.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil)
    .replacingOccurrences(of: #"['’]s(?!\p{L})"#, with: "", options: .regularExpression)
  let words = plain.split { !$0.isLetter && !$0.isNumber }.map(String.init)
  return words.map { $0.count > 3 && $0.hasSuffix("s") ? String($0.dropLast()) : $0 }
}

let smallWords: Set = ["a", "an", "and", "at", "by", "for", "from", "in", "is", "of", "on", "or", "the", "to", "with"]

/// Whether two words are forms of one: the same, or one is the other with a short ending, as in "octopus" and "octopuses".
func sameWord(_ one: String, _ other: String) -> Bool {
  let (short, long) = one.count < other.count ? (one, other) : (other, one)
  return one == other || (short.count > 3 && long.count - short.count < 3 && long.hasPrefix(short))
}

/// Whether a title may name the topic: it holds one of its words, since headlines shorten names ("Webb", "Cybertruck"),
/// or its initials, or the whole of a name that is written without spaces. The model then has to say whether it is this
/// very thing. Only the title counts, because a text can mention a topic and be about something else.
func mayName(_ topic: String, in title: String) -> Bool {
  let wanted = plainWords(topic).filter { !smallWords.contains($0) }
  let found = plainWords(title)
  let initials = String(wanted.compactMap(\.first))
  return wanted.contains { word in found.contains { sameWord(word, $0) } } || (initials.count > 2 && found.contains(initials))
    || (wanted.count == 1 && wanted[0].count > 2 && found.joined(separator: " ").contains(wanted[0]))
}

/// The numbers in a text that tell the members of a series apart: "3", "787", "S26", and "II" as "2".
func seriesNumbers(_ text: String) -> Set<String> {
  let roman = ["I": "1", "II": "2", "III": "3", "IV": "4", "V": "5", "VI": "6", "VII": "7", "VIII": "8", "IX": "9", "X": "10"]
  let words = text.split { !$0.isLetter && !$0.isNumber }.map(String.init)
  return Set(words.compactMap { roman[$0] ?? ($0.contains(where: \.isNumber) ? $0.lowercased() : nil) })
}

/// Whether an article shows none of the number that belongs to the topic's name. It is then about another member of the
/// series, or nobody can tell: the model takes Chandrayaan-2 and Falcon Heavy for Chandrayaan-3 and Falcon 9. The text
/// counts only for a title without numbers, because news of one member often mentions the others.
func lacksNumber(of topic: String, title: String, text: String) -> Bool {
  let shown = seriesNumbers(title)
  return !seriesNumbers(topic).isSubset(of: shown.isEmpty ? seriesNumbers(text) : shown)
}

/// Whether an article shows none of the letter that tells the topic from others of its series, as "Y" in "Model Y". The
/// first word and a letter with a point are left out, since they are more often an article or an initial, and so are the
/// Roman numbers, which count as numbers.
func lacksLetter(of topic: String, in article: String) -> Bool {
  let words = topic.split(separator: " ").dropFirst().map(String.init)
  let letters = words.filter { $0.count == 1 && $0.first!.isUppercase && !"IVX".contains($0) }
  return !letters.allSatisfy { letter in
    article.split { !$0.isLetter && !$0.isNumber }.contains { $0 == letter }
  }
}

/// Whether the articles write the topic as a name: with capitals inside a sentence, and never without. Kinds of things
/// are written small there ("saunas", "edge AI"). Titles do not count, since many have capitals throughout. When the
/// articles do not show it, it is not taken for a name.
func isName(_ topic: String, in texts: [String]) -> Bool {
  let wanted = plainWords(topic)
  guard !wanted.isEmpty else { return false }
  var written = false
  for text in texts {
    // A sentence at a time, because its first word has a capital anyway.
    for sentence in text.split(whereSeparator: { ".!?:".contains($0) }) {
      let words = sentence.split { !$0.isLetter && !$0.isNumber }.map(String.init)
      let plain = words.map { plainWords($0).first ?? "" }
      guard words.count >= wanted.count else { continue }
      for start in 0...(words.count - wanted.count)
      where zip(wanted, plain[start...]).allSatisfy({ sameWord($0, $1) }) {
        let telling = words[start..<(start + wanted.count)].enumerated()
          .filter { start + $0.offset > 0 && !smallWords.contains(wanted[$0.offset]) }.map(\.element)
        if telling.contains(where: { $0.first!.isLowercase }) { return false }
        if !telling.isEmpty { written = true }
      }
    }
  }
  return written
}

/// The program's name, or nothing when it says nothing about its subject and could only mislead: "My videos" turned
/// Jaguar from the car into the cat.
func telling(_ program: String) -> String {
  let empty: Set = [
    "channel", "clip", "content", "default", "demo", "example", "film", "first", "main", "my", "new", "news", "our", "page",
    "program", "programme", "project", "sample", "series", "short", "show", "test", "testing", "untitled", "video",
  ]
  let says = plainWords(program).contains { word in
    !empty.contains(word) && !smallWords.contains(word) && !word.allSatisfy(\.isNumber)
  }
  return says ? program : ""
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
topic = await definition(of: name, plan: line(request.objective), program: telling(line(request.program ?? "")))
guard let meaning = topic?.meaning else { fail("the on-device model could not say what the topic means") }
let isOneThing = isName(name, in: request.sources.map { line(withoutAnswers($0.text)) })
let sense = await kind(of: name, meaning: meaning) ?? meaning

// Each source is finished before the next is started, because the strongest are sent first. One that the model
// declines, fails on or takes too long over stays unchecked, whichever question it was. So does one with nothing to read.
for (index, source) in request.sources.enumerated() {
  let title = line(withoutAnswers(source.title))
  let text = line(withoutAnswers(source.text))
  guard (title + text).contains(where: { $0.isLetter || $0.isNumber }) else { continue }
  let article = "Article title: \(title)\nArticle text: \(text)"
  guard !lacksLetter(of: name, in: "\(title) \(text)") else { continue }
  let first: Article?
  var verdict = "not_about"
  if mayName(name, in: title) {
    guard !lacksNumber(of: name, title: title, text: text) else { continue }
    // With the name, the model tells the topic from its rivals and from other versions of it. Without it, it tells the
    // topic from its namesakes, but only as well as it knows the kind. So a no to the kind alone shows nothing.
    first = await answer(compareNamed, "Topic: \(name)\n\n\(article)")
    if first?.informsTopic == true {
      let same = await answer(compare, "Topic: \(sense)\n\n\(article)")
      guard same?.informsTopic == true else { continue }
      verdict = "about"
    }
  } else if isOneThing && !mayName(name, in: text) {
    // The model takes another thing of the kind for this one, as Avebury for Stonehenge.
    continue
  } else {
    first = await answer(compare, "Topic: \(meaning)\n\n\(article)")
    if first?.informsTopic == true {
      guard let named = await answer(compareNamed, "Topic: \(name), \(meaning)\n\n\(article)") else { continue }
      if named.informsTopic { verdict = "about" }
    }
  }
  guard let first else { continue }
  verdicts[index] = .init(verdict: verdict, subject: first.subject)
}
finish()
