// Writes a video's script, checks that a line says no more than its claims, shortens a line, and finds words to search
// footage with. The model on this Mac is small, and changes what a sentence says when it puts it in other words. So
// the claims are told in their own words. The model is asked for a headline, for which line goes with which shot, for
// search phrases, and as a second look at a line that code found nothing wrong with.
import Foundation
import FoundationModels
import NaturalLanguage

struct Writer: StudioTool {
  /// `given` has the shape that `salience.studio.writing` names for the task.
  enum Task {
    case script(Script)
    case sameMeaning(SameMeaning)
    case searchWords(SearchWords)
    case shorten(Shorten)
  }
  struct Script: Decodable {
    struct Claim: Decodable {
      let text: String
      let said_by: String?
    }
    let topic: String
    let objective: String
    let audience: String
    let actions: [String]
    let claims: [Claim]
    let seconds: Double
    let style: String?
    let pace: String?
  }
  struct SameMeaning: Decodable {
    let line: String
    let claims: [String]
  }
  struct SearchWords: Decodable {
    let wanted: String
    let tried: [String]?
  }
  struct Shorten: Decodable {
    let line: String
    let max_characters: Int
  }

  struct Order: Decodable {
    let task: Task?  // nil when what is given has not the shape for the task
    let language: String

    enum CodingKeys: CodingKey { case task, given, language }
    init(from decoder: any Decoder) throws {
      let container = try decoder.container(keyedBy: CodingKeys.self)
      language = try container.decode(String.self, forKey: .language)
      task =
        switch try container.decode(String.self, forKey: .task) {
        case "script": (try? container.decode(Script.self, forKey: .given)).map(Task.script)
        case "same_meaning": (try? container.decode(SameMeaning.self, forKey: .given)).map(Task.sameMeaning)
        case "search_words": (try? container.decode(SearchWords.self, forKey: .given)).map(Task.searchWords)
        case "shorten": (try? container.decode(Shorten.self, forKey: .given)).map(Task.shorten)
        default: nil
        }
    }
  }
  struct Settings: Codable { let model: String }

  enum Answer: Codable {
    struct Script: Codable {
      struct Line: Codable {
        let text: String
        let claims: [Int]
        let shot: Int
      }
      struct Shot: Codable {
        let action: Int
        let wanted: String
        let search: [String]
      }
      let headline: String
      let lines: [Line]
      let shots: [Shot]
    }
    struct SameMeaning: Codable {
      let adds_nothing: Bool
      let added: String
    }
    struct SearchWords: Codable { let phrases: [String] }
    struct Shorten: Codable { let line: String }

    case script(Script)
    case sameMeaning(SameMeaning)
    case searchWords(SearchWords)
    case shorten(Shorten)

    // Just the answer itself, without a word for which one it is.
    func encode(to encoder: any Encoder) throws {
      switch self {
      case .script(let answer): try answer.encode(to: encoder)
      case .sameMeaning(let answer): try answer.encode(to: encoder)
      case .searchWords(let answer): try answer.encode(to: encoder)
      case .shorten(let answer): try answer.encode(to: encoder)
      }
    }

    init(from decoder: any Decoder) throws {
      if let answer = try? Script(from: decoder) {
        self = .script(answer)
      } else if let answer = try? SameMeaning(from: decoder) {
        self = .sameMeaning(answer)
      } else if let answer = try? SearchWords(from: decoder) {
        self = .searchWords(answer)
      } else {
        self = .shorten(try Shorten(from: decoder))
      }
    }
  }

  /// Each takes the model a few seconds.
  static let mostActions = 12

  func card() async -> ToolCard {
    // The model knows more languages, but how far it keeps to the facts was only measured in English.
    ToolCard(
      tool_id: "mac-writer", version: "1", name: "The Mac's own writer", ability: "writer",
      limits: Limits(languages: ["en"]))
  }

  func obstacle() async -> Refusal? { modelObstacle() }

  func plan(_ order: Order) async throws -> Option<Settings> {
    guard closest(to: order.language, among: ["en"]) != nil else {
      throw Refusal("It writes only in English, not in \(nameOf(order.language)).")
    }
    switch order.task {
    case nil: throw Refusal("What it was given is not what this kind of writing needs.")
    case .script(let given):
      guard !given.actions.isEmpty, !given.claims.isEmpty else {
        throw Refusal("A script needs at least one action to show and one claim to tell.")
      }
      guard given.actions.count <= Self.mostActions else {
        throw Refusal("It can write a script for at most \(Self.mostActions) actions, not \(given.actions.count).")
      }
    case .shorten(let given):
      guard given.max_characters > 0 else { throw Refusal("A line cannot be shorter than nothing.") }
    case .sameMeaning, .searchWords: break
    }
    return Option(settings: Settings(model: "apple-on-device"), differs: [])
  }

  func make(_ order: Order, _ settings: Settings, in folder: URL) async throws -> Made<Answer> {
    switch order.task {
    case nil: throw Refusal("What it was given is not what this kind of writing needs.")
    case .script(let given): return Made(answer: .script(try await script(given)))
    case .sameMeaning(let given):
      let added = try await added(by: given.line, to: given.claims)
      return Made(answer: .sameMeaning(.init(adds_nothing: added == nil, added: added ?? "")))
    case .searchWords(let given):
      return Made(
        answer: .searchWords(.init(phrases: try await searchPhrases(for: given.wanted, tried: given.tried ?? []))))
    case .shorten(let given):
      guard let line = shortened(given.line, to: given.max_characters) else {
        throw Refusal("It cannot say this line in \(given.max_characters) characters without changing what it says.")
      }
      return Made(answer: .shorten(.init(line: line)))
    }
  }
}

/// Ask the model once, in a session of its own, so no answer is coloured by an earlier one.
private func ask<Answer: Generable & Sendable>(
  _ instructions: String, _ prompt: String, _ options: GenerationOptions = steady(200), patience: Double = 25
) async throws -> Answer {
  try await asking(patience) {
    try await LanguageModelSession(model: .default, instructions: instructions)
      .respond(to: prompt, generating: Answer.self, options: options).content
  }
}

// --- Whether a line adds something

private let strictly = """
  You are a strict fact checker for a news desk. You compare a sentence with the facts it was written from. Other \
  words for the same thing are fine, and so is leaving something out. It is not fine to add a reason, a result, a \
  comparison, a number, a name or a praise, to turn "can", "often" or "up to" into always, or a plan into something \
  done.
  """

@Generable private struct Comparison {
  @Guide(description: "what the sentence says that the facts do not, in ten words or fewer, or the word nothing")
  var extra: String
  @Guide(description: "whether everything the sentence says is already said in the facts")
  var allInFacts: Bool
}

/// What a line says that its facts do not, or nil when it adds nothing.
///
/// The model finds an added reason, result or praise well, but not a small slip: it let "launched in 2015" pass for
/// "entered service in 2015", and seven more of eight such. So code first asks that the line keeps to the words of its
/// facts. That also turns away harmless other words, and then the claim's own words are used, which is the safe side.
private func added(by line: String, to facts: [String]) async throws -> String? {
  let line = oneLine(line)
  let facts = facts.map(oneLine)
  let known = Set(facts.flatMap(sentences))
  if sentences(in: line).allSatisfy(known.contains) { return nil }  // the claim's own words
  let new = newNumbersAndNames(in: line, facts: facts)
  if !new.isEmpty { return new.joined(separator: ", ") }
  if let unlike = otherwiseCareful(line, facts: facts) { return unlike }
  // A line that rests on nothing may ask or invite in any words; whether it states a fact is for the model.
  let words = facts.isEmpty ? [] : newWords(in: line, facts: facts)
  if !words.isEmpty { return words.map { "\"\($0)\"" }.joined(separator: ", ") }
  let told = facts.isEmpty ? "none" : facts.joined(separator: " ")
  let comparison: Comparison = try await ask(strictly, "Facts: \(told)\nSentence: \(line)", patience: 90)
  let extra = comparison.extra.trimmingCharacters(in: .whitespacesAndNewlines.union(.punctuationCharacters))
  let isNamed = !extra.isEmpty && extra.lowercased() != "nothing"
  if comparison.allInFacts, !isNamed { return nil }
  return isNamed ? extra : "something that the claims do not say"
}

private func addsNothing(_ line: String, to facts: [String]) async throws -> Bool {
  try await added(by: line, to: facts) == nil
}

// --- A script

/// How many words a second are written for each pace. All stay under the 2.4 that a finished script may have.
private let wordsASecond = ["calm": 1.9, "steady": 2.15, "brisk": 2.35]

private func script(_ given: Writer.Script) async throws -> Writer.Answer.Script {
  let start = ContinuousClock.now
  let actions = given.actions.map(oneLine)
  let lines = lines(from: given.claims, words: Int(given.seconds * (wordsASecond[given.pace ?? "steady"] ?? 2.15)))
  guard !lines.isEmpty else {
    throw Refusal("None of the claims can be said in \(given.seconds.formatted()) seconds.")
  }
  let places = await places(of: lines.map(\.text), over: actions)
  let headline = await headline(for: given)
  var shots: [Writer.Answer.Script.Shot] = []
  for (index, action) in actions.enumerated() {
    // A script must be there within 3 minutes, also when the model is slow today.
    let isLate = start.duration(to: .now) > .seconds(110)
    let search = isLate ? [plainPhrase(action)] : try await searchPhrases(for: action, tried: [])
    // What must be seen is the action in the words of whoever asked for it. A detail that the model thinks up would be
    // looked for in the footage too.
    shots.append(.init(action: index + 1, wanted: action, search: search))
  }
  return .init(
    headline: headline,
    lines: zip(lines, places).map { .init(text: $0.text, claims: [$0.claim], shot: $1) },
    shots: shots)
}

/// The claims as they are said, as many as there is time for. The strongest come first, so they are taken in line; one
/// that does not fit any more is left out, and a shorter one after it may still fit.
///
/// A claim is told in its own words. When the model put them in lighter ones, every fifth line came to say something
/// a little different, and neither the model nor code could find that out for certain.
private func lines(from claims: [Writer.Script.Claim], words room: Int) -> [(text: String, claim: Int)] {
  var lines: [(text: String, claim: Int)] = []
  var left = room
  for (index, claim) in claims.enumerated() {
    // Of a claim of several sentences, as many as fit from the first on, unless the next one takes something back.
    var sentences = sentences(in: asIs(claim))
    var takesBack = false
    while !sentences.isEmpty, wordCount(sentences.joined(separator: " ")) > left {
      let gone = wordsOnly(sentences.removeLast()).first?.lowercased() ?? ""
      takesBack = ["but", "however", "yet", "still", "though", "although", "only", "except", "not"].contains(gone)
    }
    if sentences.isEmpty || takesBack { continue }
    let text = sentences.joined(separator: " ")
    lines.append((text, index + 1))
    left -= wordCount(text)
  }
  return lines
}

private func wordCount(_ text: String) -> Int { wordsOnly(text).count }

private func sentences(in text: String) -> [String] {
  let tokenizer = NLTokenizer(unit: .sentence)
  tokenizer.string = text
  return tokenizer.tokens(for: text.startIndex..<text.endIndex).map {
    text[$0].trimmingCharacters(in: .whitespacesAndNewlines)
  }.filter { !$0.isEmpty }
}

/// A claim in its own words, with who says it when that has to be said.
private func asIs(_ claim: Writer.Script.Claim) -> String {
  let fact = oneLine(claim.text)
  let speaker = oneLine(claim.said_by ?? "")
  if speaker.isEmpty || isNamed(speaker, in: fact) { return fact }
  // Only a word that is surely no name loses its capital.
  let plainOpenings: Set = [
    "the", "a", "an", "its", "their", "this", "these", "most", "some", "in", "at", "on", "there",
  ]
  let opening = fact.prefix { !$0.isWhitespace }.lowercased()
  return plainOpenings.contains(opening)
    ? "\(speaker) says that \(opening)\(fact.dropFirst(opening.count))" : "\(speaker) says: \(fact)"
}

@Generable private struct Places {
  @Guide(description: "for each line, in order, the number of the shot that fits it best")
  var shots: [Int]
}

/// Which shot each line is spoken over. The model says what fits. The lines keep their order all the same, because one
/// can speak of what the line before it told: "the trial", or "it".
private func places(of lines: [String], over actions: [String]) async -> [Int] {
  func list(_ texts: [String]) -> String { texts.enumerated().map { "\($0 + 1). \($1)" }.joined(separator: "\n") }
  let count = actions.count
  let evenly = lines.indices.map { $0 * count / lines.count + 1 }
  guard count > 1, lines.count > 1 else { return evenly }
  let fit: Places? = try? await ask(
    """
    You match the lines of a video's narrator with its shots. Pick for each line the shot that shows best what it is \
    about.
    """,
    "Shots:\n\(list(actions))\n\nLines:\n\(list(lines))")
  guard let fit, fit.shots.count == lines.count else { return evenly }
  return inOrder(fit.shots, shots: count)
}

/// The places nearest to the ones wished for that never go back. With enough lines every shot gets one; with fewer, no
/// shot gets two.
private func inOrder(_ wished: [Int], shots: Int) -> [Int] {
  let enough = wished.count >= shots
  // The best way to place the lines up to here, by the shot that the last one is over.
  var ways: [Int: (far: Int, places: [Int])] = [0: (0, [])]
  for wish in wished {
    var next: [Int: (far: Int, places: [Int])] = [:]
    for (last, way) in ways {
      let open = enough ? max(1, last)...min(shots, last + 1) : last + 1...max(last + 1, shots)
      for shot in open where shot <= shots {
        let far = way.far + abs(shot - wish)
        if far < next[shot]?.far ?? .max { next[shot] = (far, way.places + [shot]) }
      }
    }
    ways = next
  }
  let whole = enough ? ways[shots] : ways.min { ($0.value.far, $0.key) < ($1.value.far, $1.key) }?.value
  return whole?.places ?? wished.indices.map { $0 * shots / wished.count + 1 }
}

@Generable private struct Headline {
  @Guide(description: "three to seven words that name what the video is about")
  var headline: String
}

private func headline(for given: Writer.Script) async -> String {
  let topic = oneLine(given.topic)
  let made: Headline? = try? await ask(
    "You write the title of a short video: plain words, in sentence case, without a number, a promise or a new fact.",
    "Topic: \(topic)\nWhat the video does: \(oneLine(given.objective))")
  let known = [topic, given.objective] + given.claims.map(\.text)
  guard let title = made.map({ oneLine($0.headline) }), (2...9).contains(wordsOnly(title).count),
    // The objective is not checked by anyone, so a number or a name must come from elsewhere.
    newNumbersAndNames(in: title, facts: [topic] + given.claims.map(\.text)).isEmpty,
    (try? await addsNothing(title, to: known)) == true
  else { return String(topic.prefix(200)) }
  return title
}

// --- Words to search footage with

private let searching = """
  You choose search phrases for a library of stock video. You are told what a shot must show. Name what a film crew \
  would have pointed the camera at: the person at work, the thing, the place. Use the common names that people type. \
  No names of companies.
  """
private let searchesBefore = """


  The shot must show: A nurse gives an old man his pills
  Phrases: nurse elderly patient, nurse giving medicine, senior taking pills, hospital care
  The shot must show: Water comes out of a tap in a kitchen
  Phrases: kitchen tap water, running faucet, tap water sink, water pouring kitchen
  """

@Generable private struct Phrases {
  @Guide(description: "search phrases of two to four words, the most exact first", .count(4))
  var phrases: [String]
}

/// Phrases that were not tried yet, best first.
private func searchPhrases(for wanted: String, tried: [String]) async throws -> [String] {
  let wanted = oneLine(wanted)
  var used = Set(tried.map { oneLine($0).lowercased() })
  var phrases: [String] = []
  func take(_ phrase: String, most: Int) {
    let phrase = wordsOnly(phrase).joined(separator: " ").lowercased()
    if phrases.count < most, (1...80).contains(phrase.count), used.insert(phrase).inserted { phrases.append(phrase) }
  }
  if !tried.isEmpty {
    // What was tried was most likely too exact. The model thinks of other words for it, but hardly of fewer.
    for phrase in broader(wanted) { take(phrase, most: 3) }
  }
  // With the examples it finds better phrases, but now and then it takes a harmless shot for something unsafe.
  for (attempt, instructions) in [searching + searchesBefore, searching].enumerated() where phrases.count < 4 {
    // Asked the same again it would say the same, so then it may also choose less likely words.
    let options =
      attempt == 0 && tried.isEmpty
      ? steady(200)
      : GenerationOptions(
        samplingMode: .random(top: 40, seed: UInt64(tried.count + attempt)), maximumResponseTokens: 200)
    let made: Phrases? = try? await ask(instructions, "The shot must show: \(wanted)", options)
    for phrase in made?.phrases ?? [] { take(phrase, most: 5) }
  }
  take(plainPhrase(wanted), most: 6)
  if phrases.count < 3 { broader(wanted).forEach { take($0, most: 4) } }
  guard !phrases.isEmpty else { throw Refusal("It has no other words to search with.") }
  return phrases
}

/// The first few things that a sentence names.
private func plainPhrase(_ text: String) -> String { String(things(in: text).joined(separator: " ").prefix(80)) }

/// Two of the things at a time, then each by itself.
private func broader(_ text: String) -> [String] {
  let things = things(in: text)
  let pairs = things.indices.flatMap { one in things.indices.filter { $0 > one }.map { "\(things[one]) \(things[$0])" }
  }
  return pairs + things
}

private func things(in text: String) -> [String] {
  let words = told(in: text).filter(\.carriesMeaning)
  let nouns = words.filter { $0.kind == .noun }
  return (nouns.count > 1 ? nouns : words).prefix(4).map(\.word)
}

// --- A shorter line

/// The longest way to say a line in so many characters that only leaves out asides: what is in brackets, and what is
/// set off by commas and hangs on nothing else. The model has no part in it. In 28 tries on seven lines it dropped a
/// "usually", a "can" or a place every time, or tied words together that did not belong together.
func shortened(_ line: String, to longest: Int) -> String? {
  let line = oneLine(line)
  if line.count <= longest { return line }
  let end = String(line.reversed().prefix { ".!?…".contains($0) }.reversed())
  let pieces = pieces(of: String(line.dropLast(end.count)))
  let asides = pieces.indices.filter { isAside(pieces, $0) }.prefix(8)
  var best: String?
  for choice in 0..<(1 << asides.count) {
    let gone = Set(asides.indices.filter { choice >> $0 & 1 == 1 }.map { asides[$0] })
    var kept = ""
    for (index, piece) in pieces.enumerated() where !gone.contains(index) {
      // "The ferry, which is new, was built": without the aside there is no comma left to make.
      let closes = gone.contains(index - 1) && piece.opening == .verb && piece.text.hasPrefix(", ")
      kept += closes ? " \(piece.text.dropFirst(2))" : piece.text
    }
    kept += end
    if kept.count <= longest, kept.count > best?.count ?? 0 { best = kept }
  }
  return best
}

private struct Piece {
  let text: String  // with the comma or bracket that opens it
  let opening: NLTag?  // what kind of word it starts with
  let first: String
}

private func pieces(of line: String) -> [Piece] {
  var texts = [""]
  for (index, character) in zip(line.indices, line) {
    let rest = line[index...]
    if rest.hasPrefix(", ") || rest.hasPrefix(" (") || line[..<index].hasSuffix(")") { texts.append("") }
    texts[texts.count - 1].append(character)
  }
  return texts.map { text in
    let opening = told(in: text).first { $0.word.contains(where: \.isLetter) || $0.word.contains(where: \.isNumber) }
    return Piece(text: text, opening: opening?.kind, first: opening.map { plain($0.word) } ?? "")
  }
}

/// Whether a piece can go without changing what the rest says. Not the first one, since "In one place, ..." says where
/// the rest is true; not a condition, a doubt or a speaker; and not one that the next piece goes on from.
private func isAside(_ pieces: [Piece], _ index: Int) -> Bool {
  let piece = pieces[index]
  if index == 0 { return false }
  if piece.text.hasPrefix(" (") { return true }
  let needed: Set = [
    "although", "though", "but", "except", "unless", "if", "when", "while", "only", "not", "however", "according",
    "until",
    "despite", "without", "say", "says", "said", "reports", "reported", "estimates", "estimated", "found", "at", "as",
  ]
  let hangs: [NLTag] = [.verb, .preposition, .adverb, .particle]
  guard piece.text.hasPrefix(", "), !needed.contains(piece.first),
    ["which", "who", "where"].contains(piece.first) || piece.opening.map(hangs.contains) == true
  else { return false }
  guard index + 1 < pieces.count else { return true }
  let next = pieces[index + 1]
  return next.text.hasPrefix(" (") || next.opening.map(hangs.contains) == true
}
