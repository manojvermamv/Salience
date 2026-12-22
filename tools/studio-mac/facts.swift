// What code alone can tell about a sentence and the facts it was written from: whether it has a number or a name that
// they do not, by the same rules as `check_script` in `salience.studio.writing`, whether it uses other words, and
// whether it left out what kept a fact from saying too much.
import Foundation
import NaturalLanguage

/// The numbers and names in a sentence that are in none of its facts, as "the number 40" or "the name Siemens".
func newNumbersAndNames(in sentence: String, facts: [String]) -> [String] {
  let numbers = Set(facts.flatMap(numbers(in:)))
  let words = Set(facts.flatMap(wordsOnly).map(plain))
  var found = numbersInOrder(sentence).filter { !numbers.contains($0) }.map { "the number \($0)" }
  found += names(in: sentence).filter { !words.contains(plain($0)) }.map { "the name \($0)" }
  return found
}

func wordsOnly(_ text: String) -> [String] {
  text.matches(of: /[^\W_]+(?:['’.\-][^\W_]+)*/).map { String($0.output) }
}

/// A word as it is compared: without 's and without capitals.
func plain(_ word: String) -> String {
  word.replacing(/['’]s?$/, with: "").lowercased()
}

func names(says speaker: String, in sentence: String) -> Bool {
  let words = Set(wordsOnly(sentence).map(plain))
  return wordsOnly(speaker).allSatisfy { words.contains(plain($0)) }
}

private func names(in text: String) -> [String] {
  var found: [String] = []
  var end = text.startIndex
  var last = ""
  for match in text.matches(of: /[^\W_]+(?:['’.\-][^\W_]+)*/) {
    let word = String(match.output).replacing(/['’][^\W_]*$/, with: "")
    let gap = text[end..<match.range.lowerBound]
    let opens = last.isEmpty || gap.contains(/[.!?…:;]/) && last.wholeMatch(of: /Mrs?|Ms|Dr|Prof|St|vs|e\.g|i\.e|[A-Z]/) == nil
    if word != "I", (opens ? word.dropFirst() : word[...]).contains(where: \.isUppercase) { found.append(word) }
    (end, last) = (match.range.upperBound, String(match.output))
  }
  // A single name that opens a sentence has a capital like any other word there. macOS knows many of them.
  let tagger = NLTagger(tagSchemes: [.nameType])
  tagger.string = text
  tagger.enumerateTags(
    in: text.startIndex..<text.endIndex, unit: .word, scheme: .nameType, options: [.omitWhitespace, .omitPunctuation]
  ) { tag, range in
    if let tag, [.personalName, .placeName, .organizationName].contains(tag) { found.append(String(text[range])) }
    return true
  }
  return found
}

// --- Careful words

/// Words that decide how far a fact goes, in English. Within a group one does the work of another. A sentence may not
/// lose what its fact has of a group, and of some it may not have what its fact lacks either.
private let careful: [(words: String, alsoWhenNew: Bool)] = [
  ("not|never|no|none|cannot|without|instead of|rather than|\\w+n['’]t", true),
  ("often|usually|mostly|most|generally|typically|normally|frequently|tends?|mainly|largely", true),
  ("sometimes|occasionally|at times|now and then", true),
  ("always|every|each|all|any", true),
  ("because|so|therefore|thus|thanks to|due to|means|since", true),
  ("if|when|whenever|unless|as long as|only|while", false),
  ("may|might|can|could|able|possibly|possible|perhaps|potentially", false),
  ("some|several|certain|a few|many", false),
  ("up to|as many as|as much as|at most|no more than|a maximum of", false),
  ("at least|or more|more than|over|upwards of", false),
  ("less than|fewer than|under|below", false),
  ("about|around|roughly|nearly|almost|approximately|close to|some", false),
  ("plans?|planned|planning|expects?|expected|aims?|hopes?|hoped|intends?|wants?|proposes?|proposed|set to", false),
  (
    "says?|said|according|reports?|reported|estimates?|estimated|finds?|found|claims?|suggests?|suggested|believes?|thinks?",
    false
  ),
]

/// How a sentence is surer than its fact, or careful where the fact is not: "Bees often find more" became "Bees find
/// more", or the other way round. Looks only at the fact that the sentence is nearest to.
func otherwiseCareful(_ sentence: String, facts: [String]) -> String? {
  let words = Set(wordsOnly(sentence).map(plain))
  func shared(_ fact: String) -> Int { Set(wordsOnly(fact).map(plain)).intersection(words).count }
  guard let fact = facts.max(by: { shared($0) < shared($1) }) else { return nil }
  func first(of group: String, in text: String) -> String? {
    text.range(of: "\\b(?:\(group))\\b", options: [.regularExpression, .caseInsensitive]).map { String(text[$0]) }
  }
  for group in careful {
    let (said, known) = (first(of: group.words, in: sentence), first(of: group.words, in: fact))
    if said == nil, let known { return "that it holds without \"\(known)\", which a claim says" }
    if group.alsoWhenNew, known == nil, let said { return "\"\(said)\"" }
  }
  return nil
}

// --- Words that carry the meaning

struct Told {
  let word: String
  let lemma: String
  let kind: NLTag?

  /// Whether it is another form of the same word: slow and slowly, adjust and adjustment.
  func isForm(of other: Told) -> Bool {
    let mine = [plain(word), lemma], theirs = [plain(other.word), other.lemma]
    return mine.contains { one in
      theirs.contains { another in
        let (short, long) = one.count < another.count ? (one, another) : (another, one)
        return short == long || short.count >= 4 && long.count - short.count <= 4 && long.hasPrefix(short)
      }
    }
  }

  var carriesMeaning: Bool {
    let helpers: Set = ["be", "have", "do", "can", "will", "get", "may", "there", "also", "too"]
    return [.noun, .verb, .adjective, .adverb, .otherWord].contains(kind) && !helpers.contains(lemma)
  }
}

func told(in text: String) -> [Told] {
  let tagger = NLTagger(tagSchemes: [.lexicalClass, .lemma])
  tagger.string = text
  tagger.setLanguage(.english, range: text.startIndex..<text.endIndex)
  var found: [Told] = []
  tagger.enumerateTags(
    in: text.startIndex..<text.endIndex, unit: .word, scheme: .lexicalClass, options: [.omitWhitespace]
  ) { kind, range in
    let lemma = tagger.tag(at: range.lowerBound, unit: .word, scheme: .lemma).0?.rawValue
    found.append(Told(word: String(text[range]), lemma: (lemma ?? String(text[range])).lowercased(), kind: kind))
    return true
  }
  return found
}

/// The words of a sentence that carry its meaning and are in none of its facts, in any form.
func newWords(in sentence: String, facts: [String]) -> [String] {
  let known = facts.flatMap(told)
  return told(in: sentence).filter { word in word.carriesMeaning && !known.contains(where: word.isForm) }.map(\.word)
}

// --- Numbers

private let small: [String: Double] = {
  let units = """
    zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen \
    eighteen nineteen
    """.split(separator: " ").enumerated().map { (String($1), Double($0)) }
  let tens = "twenty thirty forty fifty sixty seventy eighty ninety".split(separator: " ").enumerated().map {
    (String($1), Double($0 * 10 + 20))
  }
  return Dictionary(uniqueKeysWithValues: units + tens)
}()
private let scales: [String: Double] = [
  "dozen": 12, "hundred": 100, "thousand": 1e3, "million": 1e6, "billion": 1e9, "trillion": 1e12,
]
private let whole: [String: Double] = ["half": 0.5, "twice": 2, "double": 2, "triple": 3]

func numbers(in text: String) -> [String] { numbersInOrder(text) }

/// Every number by its value, so that "2,000", "2000" and "two thousand" are the same. "One" alone is left out, since
/// it mostly stands for a thing: "a faulty one".
private func numbersInOrder(_ text: String) -> [String] {
  var found: [Double] = []
  var closed = 0.0  // the "two thousand" of "two thousand and twenty five"
  var open: Double?  // the "twenty" of it, that a "five" can still join
  var said: [String] = []

  func end() {
    if !said.isEmpty, said != ["one"] { found.append(closed + (open ?? 0)) }
    (closed, open, said) = (0, nil, [])
  }
  func joins(_ part: Double, _ more: Double) -> Bool {
    let rest = part.truncatingRemainder(dividingBy: 100)
    return part > 0 && (rest == 0 || more < 10 && rest.truncatingRemainder(dividingBy: 10) == 0 && rest >= 20)
  }

  let parts = /(?<figure>\d{1,3}(?:[,\x{A0}\x{202F} ]\d{3})+(?!\d)(?:\.\d+)?|\d+(?:\.\d+)?)|(?<word>[^\W\d_]+)|(?<gap>[\s\-]+)|./
  for match in text.matches(of: parts.dotMatchesNewlines()) {
    if match.output.gap != nil { continue }
    let word = match.output.word?.lowercased() ?? ""
    if let figure = match.output.figure {
      end()
      open = Double(figure.filter { $0.isNumber || $0 == "." })
    } else if let value = small[word] {
      if let part = open, !joins(part, value) { end() }
      open = (open ?? 0) + value
    } else if let scale = scales[word.hasSuffix("s") ? String(word.dropLast()) : word] {
      let scaled = (open ?? 1) * scale
      if scale < 1000 { open = scaled } else { (closed, open) = (closed + scaled, nil) }
    } else if let value = whole[word] {
      end()
      found.append(value)
      continue
    } else if word == "and", !said.isEmpty {
      continue
    } else {
      end()
      continue
    }
    said.append(word.isEmpty ? "figure" : word)
  }
  end()
  return found.map { $0 == $0.rounded() && abs($0) < 1e15 ? String(Int($0)) : String($0) }
}
