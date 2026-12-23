// What code alone can tell about a sentence and the facts it was written from: whether it uses words that they do not
// have, whether it leaves something out, and whether it lost what kept a fact from saying too much. It knows English.
import Foundation
import NaturalLanguage

func wordsOnly(_ text: String) -> [String] {
  text.matches(of: /[^\W_]+(?:['’.\-][^\W_]+)*/).map { String($0.output) }
}

/// A word as it is compared: without 's, without capitals, and a number without commas.
func plain(_ word: String) -> String {
  word.replacing(/['’]s?$/, with: "").replacing(/(\d)[,\x{A0}\x{202F}](?=\d)/) { $0.output.1 }.lowercased()
}

/// The words between spaces, without the marks around them. Unlike `wordsOnly` it tells 3% from 3, and $5 from €5.
func written(_ text: String) -> [String] {
  text.split(whereSeparator: \.isWhitespace).map {
    plain($0.trimmingCharacters(in: CharacterSet(charactersIn: ".,;:!?…\"“”„'‘’()[]–—")))
  }.filter { !$0.isEmpty }
}

/// Whether a sentence gives this name as the one who says it. "Nvidia's new chip" only names it, and in "the man who
/// sued Tesla said" it is the man. The same rule is in `check_script`, and a test holds both to the same sentences.
func isSaid(by speaker: String, in sentence: String) -> Bool {
  let words = wordsOnly(speaker.replacing(/^the\s+/.ignoresCase(), with: ""))
  if words.isEmpty { return false }
  let name = words.map(NSRegularExpression.escapedPattern).joined(separator: #"\W+"#)
  let says =
    "says?|said|reports?|reported|writes|wrote|warns?|warned|argues?|argued|estimates|estimated|believes?|believed"
  let saysThat =
    "(?:announced|claims?|claimed|found|finds?|states?|stated|told|confirmed|explained|shows?|showed) that"
  let before = #"(?:\baccording to|[,"”’!?]\s+(?:\#(says)))\s+(?:the\s+)?\#(name)(?!\w|['’]s?\b)"#
  if sentence.range(of: before, options: [.regularExpression, .caseInsensitive]) != nil { return true }
  let after = #"\b\#(name)(?:,[^,.]{1,80},)?\s+(?:\#(says)|\#(saysThat))\b"#
  let ofAnother =
    #"\b(?:of|by|(?!(?:morn|even)ing\b)\w+(?:ed|ing)|(?:who|that|which)(?:\s+[^\s,.;:]+){1,4})\s+(?:(?:the|an?)\s+)?$"#
  var rest = sentence.startIndex..<sentence.endIndex
  while let found = sentence.range(of: after, options: [.regularExpression, .caseInsensitive], range: rest) {
    let start = sentence[..<found.lowerBound]
    if start.range(of: ofAnother, options: [.regularExpression, .caseInsensitive]) == nil { return true }
    rest = found.upperBound..<sentence.endIndex
  }
  return false
}

func sentences(in text: String) -> [String] {
  let tokenizer = NLTokenizer(unit: .sentence)
  tokenizer.string = text
  return tokenizer.tokens(for: text.startIndex..<text.endIndex).map {
    text[$0].trimmingCharacters(in: .whitespacesAndNewlines)
  }.filter { !$0.isEmpty }
}

func finds(_ words: String, in text: String) -> String? {
  text.range(of: "\\b(?:\(words))\\b", options: [.regularExpression, .caseInsensitive]).map { String(text[$0]) }
}

// --- Careful words

/// Words that decide how far a fact goes. Within a group one does the work of another. A sentence may not lose what
/// its fact has of a group, and of some it may not have what its fact lacks either.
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
    "says?|said|according|reports?|reported|estimates?|estimated|finds?|found|claims?|suggests?|suggested|believes?",
    false
  ),
  // Not yet a fact, or not one for everybody.
  (
    "accus\\w+|alleg\\w+|den(?:y|ies|ied|ying|ials?)|doubt\\w*|suspect\\w*|suspicio\\w+|blam\\w+|disput\\w+|promis\\w+"
      + "|unclear",
    true
  ),
]

/// How a sentence is surer than its fact, or careful where the fact is not: "Bees often find more" became "Bees find
/// more", or the other way round. Looks only at the fact that the sentence is nearest to.
func otherwiseCareful(_ sentence: String, facts: [String]) -> String? {
  let words = Set(wordsOnly(sentence).map(plain))
  func shared(_ fact: String) -> Int { Set(wordsOnly(fact).map(plain)).intersection(words).count }
  guard let fact = facts.max(by: { shared($0) < shared($1) }) else { return nil }
  for group in careful {
    let (said, known) = (finds(group.words, in: sentence), finds(group.words, in: fact))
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
    let mine = [plain(word), lemma]
    let theirs = [plain(other.word), other.lemma]
    return mine.contains { one in
      theirs.contains { another in
        let (short, long) = one.count < another.count ? (one, another) : (another, one)
        return short == long
          || short.count >= 4 && long.count - short.count <= 4 && long.hasPrefix(short) && !short.contains(/\d/)
      }
    }
  }

  var isNumber: Bool { kind == .number || word.contains(/\d/) }

  var carriesMeaning: Bool {
    let helpers: Set = ["be", "have", "do", "can", "will", "get", "may", "there", "also", "too"]
    let kinds: Set<NLTag?> = [.noun, .verb, .adjective, .adverb, .otherWord]
    return isNumber || kinds.contains(kind) && !helpers.contains(lemma)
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

/// The words of a sentence that carry its meaning and are in none of these texts, in any form.
func newWords(in sentence: String, facts: [String]) -> [String] {
  let known = facts.flatMap(told)
  let figures = Set(written(sentence).filter { $0.contains(/\d/) }).subtracting(facts.flatMap(written))
  if !figures.isEmpty { return figures.sorted() }
  return told(in: sentence).filter { word in word.carriesMeaning && !known.contains(where: word.isForm) }.map(\.word)
}

// --- Footnote marks

/// A text without marks such as "[2]" or "[3, 4]", which nobody says. Everything else in brackets stays: "(mice)" or
/// "(unproven)" can be what makes the sentence true.
func withoutFootnotes(_ text: String) -> String {
  text.replacing(#/\s*\[\d{1,3}(?:\s?[,–-]\s?\d{1,3})*\](?=[\s.,;:!?"”\[]|$)/#, with: "")
}

// --- Pointing back

/// Whether a claim speaks of something told before it: "The company denies this.", "The ferry can carry them." With
/// `clearly`, one that only opens as such claims do does not count: "So far, ...", "Both Bosch and ...", "Still water".
func pointsBack(_ claim: String, speaker: String, clearly: Bool) -> Bool {
  guard let first = sentences(in: claim).first, let opening = wordsOnly(first).first?.lowercased() else { return false }
  // "According to Bosch, its plant ...": there the speaker is what it points to.
  let toSomeone: Set = ["it", "its", "they", "their", "them", "he", "she", "his", "her", "both"]
  let toWhatWasSaid: Set = [
    "this", "that", "these", "those", "such", "neither", "either", "so", "but", "however", "yet", "still", "also",
    "instead", "then", "otherwise", "afterwards", "meanwhile", "and", "or", "nor", "therefore", "thus",
  ]
  let opensAlone =
    #"^\W*(?:so far|both\b[^,.;]+ and|(?:n?either|such|still|then) \w|those who|it (?:is|was|['’]s|takes)\b)"#
  let onlyOpensSo = clearly && first.range(of: opensAlone, options: [.regularExpression, .caseInsensitive]) != nil
  let opens = toWhatWasSaid.contains(opening) || speaker.isEmpty && toSomeone.contains(opening)
  if opens, !onlyOpensSo { return true }
  let bare = #"\b(?:this|that|these|those|it|them|so)(?=\s*[.,;:!?])"#
  let answers =
    #"\b(?:den(?:y|ies|ied)|reject\w*|disput\w+|contest\w*|refut\w+|contradict\w*|confirm\w*)"#
    + #" (?:it|this|that|these|those|them|the (?:claims?|accusations?|allegations?|charges?|reports?|findings?))\b"#
  return first.range(of: "\(bare)|\(answers)", options: [.regularExpression, .caseInsensitive]) != nil
}

/// Whether a claim that points back takes away from what it points to, so that this must not be told alone.
func takesBack(_ claim: String) -> Bool {
  let doubts =
    #"not|never|no|only|cannot|\w+n['’]t|wrong|false|untrue|mistaken|until|but|however|den(?:y|ies|ied)|reject\w*"#
    + #"|disput\w+|contest\w*|refut\w+|contradict\w*|doubt\w*|unclear|withdr\w+|failed|same"#
  return finds(doubts, in: claim) != nil
}
