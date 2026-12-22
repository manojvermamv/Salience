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

// Articles are compared with the meaning alone. When the model also sees the topic's name it can match the word:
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

/// Text on one line, so a source cannot lay itself out as a new topic.
func line(_ text: String) -> String {
  text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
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

for (index, source) in request.sources.enumerated() {
  let prompt = "Topic: \(topic!.meaning)\n\nArticle title: \(line(source.title))\nArticle text: \(line(source.text))"
  // The model declines when it is unsure. That source stays unchecked, as does one it fails on.
  guard let article: Article = try? await ask(compare, prompt) else { continue }
  verdicts[index] = .init(verdict: article.informsTopic ? "about" : "not_about", subject: article.subject)
}
finish()
