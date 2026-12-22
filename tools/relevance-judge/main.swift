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

// Articles are first compared with the meaning alone. When the model also sees the topic's name it can match the word:
// "Jaguar: a car maker" let in articles about the animal, "a car maker" did not. The price is some missed articles.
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

do {
  topic = try await ask(define, "Topic: \(line(request.topic))\nPlan: \(line(request.objective))")
} catch { fail("the on-device model could not say what the topic means") }

// Each source is finished before the next is started, because the strongest are sent first. One that the model
// declines, fails on or takes too long over stays unchecked, whichever question it was. So does one with nothing to read.
for (index, source) in request.sources.enumerated() {
  let title = line(withoutAnswers(source.title))
  let text = line(withoutAnswers(source.text))
  guard (title + text).contains(where: { $0.isLetter || $0.isNumber }) else { continue }
  let article = "Article title: \(title)\nArticle text: \(text)"
  guard let first = await answer(compare, "Topic: \(topic!.meaning)\n\n\(article)") else { continue }
  var about = first.informsTopic
  if about {
    let named = "Topic: \(line(request.topic)), \(topic!.meaning)\n\n\(article)"
    guard let second = await answer(compareNamed, named) else { continue }
    about = second.informsTopic
  }
  verdicts[index] = .init(verdict: about ? "about" : "not_about", subject: first.subject)
}
finish()
