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

/// Whether a sentence gives this name as the one who says it. "Nvidia's new chip" only names Nvidia. The same rule is in
/// `check_script`.
func isSaid(by speaker: String, in sentence: String) -> Bool {
  let words = wordsOnly(speaker.replacing(/^the\s+/.ignoresCase(), with: ""))
  if words.isEmpty { return false }
  let name = words.map(NSRegularExpression.escapedPattern).joined(separator: #"\W+"#)
  let says =
    "says?|said|reports?|reported|writes|wrote|warns?|warned|argues?|argued|estimates|estimated|believes?|believed"
    + "|(?:announced|claims?|claimed|found|finds?|states?|stated|told|confirmed|explained|shows?|showed) that"
  let before = #"\b(?:according to|\#(says))\s+(?:the\s+)?\#(name)(?!\w|['’]s?\b)"#
  let after = #"\b\#(name)(?:,[^,.]{1,80},)?\s+(?:\#(says))\b"#
  return sentence.range(of: "\(before)|\(after)", options: [.regularExpression, .caseInsensitive]) != nil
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

// --- Asides

/// The ways to say a sentence without some of its asides, the shortest last. Only what is certainly an aside may go: in
/// brackets, or after ", which" and ", who", and without a condition, a place, a time, a limit, a number, a name or a
/// denial in it. "The pill is safe (for adults only)" stays whole.
func withoutAsides(_ sentence: String) -> [String] {
  let end = String(sentence.reversed().prefix { ".!?…".contains($0) }.reversed())
  let pieces = pieces(of: String(sentence.dropLast(end.count)))
  let asides = pieces.indices.filter { isAside(pieces, $0) }.prefix(6)
  return (0..<(1 << asides.count)).map { choice in
    let gone = Set(asides.indices.filter { choice >> $0 & 1 == 1 }.map { asides[$0] })
    var kept = ""
    for (index, piece) in pieces.enumerated() where !gone.contains(index) {
      // "The ferry, which is new, was built": without the aside there is no comma left to make.
      let closes = gone.contains(index - 1) && piece.hasPrefix(", ")
      kept += closes ? " \(piece.dropFirst(2))" : piece
    }
    return kept + end
  }.sorted { $0.count > $1.count }
}

/// A sentence cut before each comma and around each bracket.
private func pieces(of sentence: String) -> [String] {
  var pieces = [""]
  for (index, character) in zip(sentence.indices, sentence) {
    let rest = sentence[index...]
    if rest.hasPrefix(", ") || rest.hasPrefix(" (") || sentence[..<index].hasSuffix(")") { pieces.append("") }
    pieces[pieces.count - 1].append(character)
  }
  return pieces
}

private func isAside(_ pieces: [String], _ index: Int) -> Bool {
  let piece = pieces[index]
  guard index > 0, piece.hasPrefix(" (") || piece.hasPrefix(", which ") || piece.hasPrefix(", who ") else {
    return false
  }
  let limits =
    "in|at|on|near|since|until|till|during|before|after|by|within|from|between|for|inside|outside|across|throughout"
    + "|now|today|still|yet|already|currently|then|once|later|years?|months?|weeks?|days?|hours?|minutes?|but|except"
    + "|although|though|however|where|whose|other|else|first|last|next"
  let words = wordsOnly(piece)
  let hasLimit = finds(limits, in: piece) != nil || careful.contains { finds($0.words, in: piece) != nil }
  let hasNumberOrName =
    told(in: piece).contains(where: \.isNumber) || words.contains { $0.contains(where: \.isUppercase) }
  if words.isEmpty || hasLimit || hasNumberOrName { return false }
  // What follows has to be the rest of the main statement, and not something that hangs on the aside.
  guard index + 1 < pieces.count, !pieces[index + 1].hasPrefix(" (") else { return true }
  let next = told(in: pieces[index + 1]).first { $0.word.contains(where: \.isLetter) }
  return next?.kind == .verb
}

// --- Pointing back

/// Whether a claim speaks of something told before it: "The company denies this.", "It can carry up to 120 cars."
func pointsBack(_ claim: String, speaker: String) -> Bool {
  guard let first = sentences(in: claim).first, let opening = wordsOnly(first).first?.lowercased() else { return false }
  // "According to Bosch, its plant ...": there the speaker is what it points to.
  let toSomeone: Set = ["it", "its", "they", "their", "them", "he", "she", "his", "her", "both"]
  let toWhatWasSaid: Set = [
    "this", "that", "these", "those", "such", "neither", "either", "so", "but", "however", "yet", "still", "also",
    "instead", "then", "otherwise", "afterwards", "meanwhile", "and", "or", "nor", "therefore", "thus",
  ]
  if toWhatWasSaid.contains(opening) || speaker.isEmpty && toSomeone.contains(opening) { return true }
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
