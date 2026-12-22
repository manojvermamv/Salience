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
// "Jaguar: a car maker" let in articles about the animal, "a car maker" did not.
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

// Asked when the first question did not say yes. It misses some articles because they and the topic have only a name
// in common; with the topic's words hidden, what is left of the article has to fit the meaning.
let compareHidden = """
  You check whether an article fits a topic. In the article some words are hidden as [hidden]. First work out what \
  the article is about from the words you can see. Then say whether that is the topic, or an example, a part or a use \
  of it. If it is about something else, the answer is no.
  """

@Generable struct HiddenArticle {
  @Guide(description: "what the article is mainly about, in ten words or fewer, saying what kind of thing any name stands for")
  var subject: String
  @Guide(description: "whether that subject is the topic, or an example, a part or a use of it")
  var fits: Bool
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

/// A pattern for the words of these names, alone or with a plural or possessive ending. Nil when there are none.
func pattern(for names: [String]) -> String? {
  let small = ["an", "and", "at", "by", "for", "from", "how", "in", "of", "on", "or", "the", "to", "why", "with"]
  var words: Set<String> = []
  for word in names.joined(separator: " ").lowercased().split(whereSeparator: { !$0.isLetter && !$0.isNumber })
  where word.count > 1 && !small.contains(String(word)) {
    words.insert(String(word))
    if word.count > 2 && word.hasSuffix("s") { words.insert(String(word.dropLast())) }
  }
  return words.isEmpty ? nil : "\\b(?:\(words.sorted().joined(separator: "|")))(?:e?s)?(?:['’]s)?\\b"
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

/// What a question is asked about, with the topic's meaning and never its name.
@MainActor func prompt(_ source: Request.Source, hiding words: String? = nil) -> String {
  func shown(_ text: String) -> String {
    guard let words else { return line(text) }
    return line(text).replacingOccurrences(of: words, with: "[hidden]", options: [.regularExpression, .caseInsensitive])
  }
  return "Topic: \(topic!.meaning)\n\nArticle title: \(shown(source.title))\nArticle text: \(shown(source.text))"
}

// The model declines when it is unsure. A source that neither question could decide stays unchecked.
// Every source is asked the first question before any is asked the second, in case time runs out.
for (index, source) in request.sources.enumerated() {
  guard let article: Article = try? await ask(compare, prompt(source)) else { continue }
  verdicts[index] = .init(verdict: article.informsTopic ? "about" : "not_about", subject: article.subject)
}
let words = pattern(for: [request.topic, topic!.name])
for (index, source) in request.sources.enumerated() where verdicts[index].verdict != "about" {
  guard let article: HiddenArticle = try? await ask(compareHidden, prompt(source, hiding: words)) else { continue }
  // A second no leaves the first one's subject, which was read with nothing hidden.
  if article.fits || verdicts[index].verdict == "unchecked" {
    verdicts[index] = .init(verdict: article.fits ? "about" : "not_about", subject: article.subject)
  }
}
finish()
