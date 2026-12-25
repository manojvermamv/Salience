// Composes a quiet piece of music to lay under speech, and plays it, all by calculation. There are no recordings and no
// sound fonts in it, so it belongs to nobody else. The name of the job decides the piece, so the same job gives the
// same one.
import CryptoKit
import Foundation

struct Music: StudioTool {
  struct Order: Decodable {
    let mood: String
    let seconds: Double
  }
  struct Settings: Codable { let feel: Feel }

  static let rate = 48_000.0
  private static let longest = 600.0

  func card() async -> ToolCard {
    ToolCard(
      tool_id: "mac-music", version: "1", name: "Music made on this Mac", ability: "music", origin: "generated",
      limits: Limits(max_seconds: Self.longest))
  }

  func obstacle() async -> Refusal? { nil }

  func plan(_ order: Order) async throws -> Option<Settings> {
    guard order.seconds <= Self.longest else {
      throw Refusal("It can make at most \(Int(Self.longest / 60)) minutes of music.")
    }
    guard order.seconds > 0 else { throw Refusal("A piece of music needs a length.") }
    return Option(settings: Settings(feel: Feel(mood: order.mood)), differs: [])
  }

  func make(_ order: Order, _ settings: Settings, in folder: URL, as name: String) async throws -> Made<NoAnswer> {
    guard order.seconds > 0, order.seconds <= Self.longest else { throw Refusal("This length cannot be made.") }
    var chance = Chance(name)
    let piece = Piece(settings.feel, seconds: order.seconds, &chance)
    let file = folder.appending(path: "\(name).wav")
    try save(wav(played(piece, seconds: order.seconds, &chance), rate: Int(Self.rate), channels: 2), to: file)
    return Made(files: [MadeFile(path: file.path, media_type: "audio/wav")])
  }
}

enum Feel: String, Codable {
  case calm, lively, serious

  /// Whatever else a mood says, the piece is calm.
  init(mood: String) {
    let lively =
      "lively|upbeat|up-beat|energetic|energy|happy|cheerful|playful|fun|bright|fast|driving|exciting|excited|joyful"
      + "|optimistic|uplifting|dynamic|positive|modern"
    let serious =
      "serious|sad|somber|sombre|dark|tense|tension|dramatic|melanchol\\w+|grave|urgent|worried|worrying|mysterious"
      + "|suspense\\w*|thoughtful|reflective|sober"
    // The first word that says something decides, as in "calm, a little sad".
    let calm = "calm|quiet|gentle|soft|relaxed|peaceful|warm"
    var first: (String.Index, Feel)?
    for (words, feel) in [(calm, Feel.calm), (lively, .lively), (serious, .serious)] {
      guard let found = mood.range(of: "\\b(?:\(words))\\b", options: [.regularExpression, .caseInsensitive])
      else { continue }
      if first == nil || found.lowerBound < first!.0 { first = (found.lowerBound, feel) }
    }
    self = first?.1 ?? .calm
  }
}

/// Chance that is always the same for one name.
struct Chance: RandomNumberGenerator {
  private var state: UInt64

  init(_ name: String) {
    state = SHA256.hash(data: Data(name.utf8)).prefix(8).reduce(0) { $0 << 8 | UInt64($1) }
  }

  mutating func next() -> UInt64 {
    state &+= 0x9E37_79B9_7F4A_7C15
    var mixed = state
    mixed = (mixed ^ (mixed >> 30)) &* 0xBF58_476D_1CE4_E5B9
    mixed = (mixed ^ (mixed >> 27)) &* 0x94D0_49BB_1331_11EB
    return mixed ^ (mixed >> 31)
  }

  mutating func one<Choice>(of choices: [Choice]) -> Choice { choices[Int.random(in: 0..<choices.count, using: &self)] }
  mutating func number(_ range: ClosedRange<Double>) -> Double { Double.random(in: range, using: &self) }
}

// --- The piece

struct Note {
  var beat: Double
  var beats: Double
  let pitch: Int  // as on a keyboard, where 60 is the middle C
  var loud: Double
}

/// All that is played, in beats from the start. There are four beats in a bar, and one chord.
struct Piece {
  let feel: Feel
  let beatSeconds: Double
  private(set) var chords: [Note] = []
  private(set) var melody: [Note] = []
  private(set) var broken: [Note] = []  // the notes of the chords one after another
  private(set) var bass: [Note] = []
  private(set) var kicks: [Double] = []
  private(set) var shakes: [(beat: Double, loud: Double)] = []

  private typealias Rhythm = [(beat: Double, beats: Double)]

  init(_ feel: Feel, seconds: Double, _ chance: inout Chance) {
    self.feel = feel
    let tempo =
      switch feel {
      case .calm: chance.number(68...80)
      case .lively: chance.number(100...114)
      case .serious: chance.number(60...70)
      }
    // The tempo gives way a little, so that the piece ends with a whole bar.
    let bars = max(1, Int((seconds * tempo / 240).rounded()))
    beatSeconds = seconds / Double(bars * 4)

    let scale = feel == .serious ? [0, 2, 3, 5, 7, 8, 10] : [0, 2, 4, 5, 7, 9, 11]
    let five = feel == .serious ? [0, 3, 5, 7, 10] : [0, 2, 4, 7, 9]  // of which any two go together
    let key = Int.random(in: 0...11, using: &chance)
    let steps = Self.steps(feel, bars, &chance)
    let tunes = (Self.tune(feel, &chance), Self.tune(feel, &chance))
    let order = chance.one(of: [[0, 1, 2, 1], [0, 2, 1, 2], [2, 1, 0, 1], [0, 1, 2, 3]])

    var last = 76  // the note that the melody was on
    for (bar, step) in steps.enumerated() {
      let start = Double(bar * 4)
      let isEnd = bar == bars - 1
      func pitchClass(_ above: Int) -> Int { (key + scale[(step + above) % 7]) % 12 }
      let triad = [0, 2, 4].map(pitchClass)
      // The chord lies around the middle of the keyboard, so that it moves little from one to the next.
      let voices = triad.map { Self.nearest($0, to: 58) }.sorted()
      for pitch in voices { chords.append(Note(beat: start, beats: 4, pitch: pitch, loud: 1)) }
      // A ninth makes the first and the fourth chord softer.
      if step == 0 || step == 3, !isEnd {
        chords.append(Note(beat: start, beats: 4, pitch: Self.nearest(pitchClass(1), to: 65), loud: 0.6))
      }

      let root = Self.nearest(triad[0], to: 40)
      if feel == .lively, !isEnd {
        for (beat, beats) in [(0.0, 1.4), (1.5, 0.5), (2.0, 1.4), (3.5, 0.5)] {
          let pitch = beat == 3.5 ? Self.nearest(triad[2], to: 43) : root
          bass.append(Note(beat: start + beat, beats: beats, pitch: pitch, loud: beat == 0 ? 1 : 0.75))
        }
      } else {
        bass.append(Note(beat: start, beats: 3.9, pitch: root, loud: 1))
      }

      let joined = bar > 0 || bars < 4  // the chords are alone in the first bar
      if joined, !isEnd {
        let high = voices + [voices[0] + 12]
        let each = feel == .serious ? 1.0 : 0.5
        for place in 0..<Int(4 / each) {
          let pitch = high[order[place % 4] % high.count] + 12
          let loud = (place % 4 == 0 ? 0.55 : 0.4) * chance.number(0.8...1)
          broken.append(Note(beat: start + Double(place) * each, beats: each, pitch: pitch, loud: loud))
        }
        if feel == .lively {
          kicks += [start, start + 2]
          for place in 0..<8 { shakes.append((start + Double(place) / 2, place % 2 == 1 ? 1 : 0.45)) }
        }
      }

      // Four phrases of four bars, of which the third is another one. Each ends with a bar that breathes.
      guard joined || bars < 3 else { continue }
      if isEnd {
        melody.append(Note(beat: start, beats: 4, pitch: Self.nearest(triad[0], to: last), loud: 0.9))
        continue
      }
      let tune = (bar / 4) % 4 == 2 ? tunes.1 : tunes.0
      let half = bar % 2
      if bar % 4 == 3 {
        last = Self.nearest(triad[1], to: last)
        melody.append(Note(beat: start, beats: 3, pitch: last, loud: 0.8))
        continue
      }
      for (place, (beat, beats)) in tune.rhythm.enumerated() where Int(beat / 4) == half {
        let inBar = beat - Double(half * 4)
        let wanted = min(84, max(67, last + tune.moves[place]))
        // Long notes and the first of a bar belong to the chord. Those between only have to be in the key.
        let fits = inBar == 0 || beats >= 1.5 ? triad : five.map { (key + $0) % 12 }
        last = min(86, max(65, fits.map { Self.nearest($0, to: wanted) }.min { abs($0 - wanted) < abs($1 - wanted) }!))
        melody.append(
          Note(beat: start + inBar, beats: beats, pitch: last, loud: (inBar == 0 ? 1 : 0.8) * chance.number(0.85...1)))
      }
    }
  }

  /// The chord of each bar, as a step of the scale. It comes home at the end.
  private static func steps(_ feel: Feel, _ bars: Int, _ chance: inout Chance) -> [Int] {
    let known: [[Int]] =
      switch feel {
      case .calm: [[0, 4, 5, 3], [0, 5, 3, 4], [0, 2, 3, 4], [0, 3, 5, 4], [0, 3, 0, 4]]
      case .lively: [[0, 4, 5, 3], [0, 3, 5, 4], [0, 5, 3, 4], [0, 3, 0, 4]]
      case .serious: [[0, 5, 2, 6], [0, 3, 5, 6], [0, 5, 3, 6], [0, 2, 5, 6]]
      }
    let first = chance.one(of: known)
    let second = chance.one(of: known.filter { $0 != first })
    var steps = (0..<bars).map { ($0 / 4 % 4 == 2 ? second : first)[$0 % 4] }
    steps[bars - 1] = 0
    if bars > 2 { steps[bars - 2] = feel == .serious ? 6 : chance.one(of: [3, 4]) }
    return steps
  }

  /// Two bars of rhythm, and how the melody moves with it.
  private static func tune(_ feel: Feel, _ chance: inout Chance) -> (rhythm: Rhythm, moves: [Int]) {
    let known: [Rhythm] =
      switch feel {
      case .calm:
        [
          [(0, 2), (2, 1), (3, 1), (4, 3)], [(0, 1.5), (1.5, 0.5), (2, 2), (4, 2), (6, 1.5)],
          [(1, 1), (2, 2), (5, 1), (6, 2)], [(0, 3), (3, 1), (4, 1), (5, 2)],
        ]
      case .lively:
        [
          [(0, 1), (1, 0.5), (1.5, 1), (3, 1), (4, 1.5), (5.5, 0.5), (6, 1.5)],
          [(0, 0.5), (0.5, 0.5), (1, 1), (2.5, 1), (4, 0.5), (4.5, 1), (6, 1.5)],
          [(0, 1.5), (1.5, 1.5), (3, 1), (4, 1), (5, 0.5), (5.5, 2)],
        ]
      case .serious: [[(0, 3), (3, 1), (4, 4)], [(0, 2), (2, 2), (4, 3)], [(1, 1), (2, 2), (4, 2), (6, 2)]]
      }
    let rhythm = chance.one(of: known)
    // It goes one way in the first bar and comes back in the second.
    let way = chance.one(of: [1, -1])
    let moves = rhythm.map { (note: (beat: Double, beats: Double)) in
      (note.beat < 4 ? way : -way) * chance.one(of: [1, 2, 2, 3, 4]) * (chance.number(0...1) < 0.2 ? -1 : 1)
    }
    return (rhythm, moves)
  }

  private static func nearest(_ pitchClass: Int, to pitch: Int) -> Int {
    let below = pitch - ((pitch - pitchClass) % 12 + 12) % 12
    return pitch - below <= 6 ? below : below + 12
  }
}

// --- Playing it

/// Both sides of a sound.
private struct Sides {
  var left: [Double]
  var right: [Double]

  init(_ count: Int) { (left, right) = ([Double](repeating: 0, count: count), [Double](repeating: 0, count: count)) }

  mutating func add(_ value: Double, at place: Int, side: Double) {
    left[place] += value * (1 - side)
    right[place] += value * (1 + side)
  }
}

private func hertz(_ pitch: Int) -> Double { 440 * pow(2, Double(pitch - 69) / 12) }

/// The whole piece, one sample of the left and one of the right in turn.
private func played(_ piece: Piece, seconds: Double, _ chance: inout Chance) -> [Float] {
  let count = Int((seconds * Music.rate).rounded())
  let beat = piece.beatSeconds
  var dry = Sides(count)
  var wet = Sides(count)  // what goes into the room as well

  for note in piece.chords {
    let from = chance.number(0...2047)  // the same on both sides, or one of them could be much louder
    for side in [-1.0, 1.0] {
      swell(note, beat, detuned: 1 + side * 0.0012, from: from, side: side * 0.7, loud: 0.034, into: &wet)
    }
  }
  for note in piece.bass { low(note, beat, loud: piece.feel == .lively ? 0.17 : 0.15, into: &dry) }
  let ring = piece.feel == .lively ? 0.6 : 1.0
  for (place, note) in piece.broken.enumerated() {
    pluck(note, beat, ring: ring * 0.55, side: place % 2 == 0 ? -0.45 : 0.45, loud: 0.13, into: &wet)
  }
  for note in piece.melody { pluck(note, beat, ring: ring * 1.1, side: 0, loud: 0.24, into: &wet) }
  for start in piece.kicks { kick(start * beat, into: &dry) }
  for shake in piece.shakes { shaker(shake.beat * beat, loud: 0.4 * shake.loud, into: &dry, &chance) }

  let room = echoes(of: wet)
  var both = [Float](repeating: 0, count: count * 2)
  let (inward, outward) = (min(0.8, seconds / 5) * Music.rate, min(3.0, seconds * 0.3) * Music.rate)
  var sides = [wet.left, wet.right]
  for side in 0..<2 {
    let (straight, echo) = side == 0 ? (dry.left, room.left) : (dry.right, room.right)
    for at in 0..<count { sides[side][at] += straight[at] + 0.3 * echo[at] }
    withoutRumble(&sides[side])
    for at in 0..<count {
      let fade = min(1, Double(at) / inward) * min(1, Double(count - 1 - at) / outward)
      sides[side][at] *= pow(sin(fade * .pi / 2), 2)
    }
  }
  // Both sides alike, as loud as speech likes it, and never so loud that a peak would be cut off.
  var gains = sides.map { side in
    pow(10, -19.0 / 20) / max(1e-9, (side.reduce(0) { $0 + $1 * $1 } / Double(count)).squareRoot())
  }
  let peak = zip(sides, gains).map { side, gain in side.reduce(0) { max($0, abs($1)) } * gain }.max()!
  gains = gains.map { $0 * min(1, 0.84 / peak) }
  for at in 0..<count {
    both[2 * at] = Float(sides[0][at] * gains[0])
    both[2 * at + 1] = Float(sides[1][at] * gains[1])
  }
  return both
}

/// Where a note is in the sound, `more` seconds of dying away included. Nil when it lies beyond the end.
private func span(_ start: Double, _ length: Double, _ count: Int) -> (first: Int, length: Int)? {
  let first = Int(start * Music.rate)
  let samples = min(Int(length * Music.rate), count - first)
  return samples > 0 ? (first, samples) : nil
}

/// One wave of a soft, warm sound.
private let warm: [Double] = (0...2048).map { place in
  let turn = 2 * Double.pi * Double(place) / 2048
  return (1...6).reduce(0) { $0 + sin(Double($1) * turn) / pow(Double($1), 1.7) }
}

/// A note of the chords, which comes and goes slowly and runs over into the next.
private func swell(
  _ note: Note, _ beat: Double, detuned: Double, from: Double, side: Double, loud: Double, into sound: inout Sides
) {
  let (rise, fall) = (min(0.7, note.beats * beat / 3), 1.1)
  guard let (first, count) = span(note.beat * beat, note.beats * beat + fall, sound.left.count) else { return }
  let step = hertz(note.pitch) * detuned / Music.rate * 2048
  var place = from
  let held = note.beats * beat
  for at in 0..<count {
    let moment = Double(at) / Music.rate
    let shape = moment < rise ? moment / rise : moment > held ? max(0, 1 - (moment - held) / fall) : 1
    let index = Int(place)
    let value = warm[index] + (warm[index + 1] - warm[index]) * (place - Double(index))
    sound.add(value * shape * shape * (3 - 2 * shape) * note.loud * loud, at: first + at, side: side)
    place += step
    if place >= 2048 { place -= 2048 }
  }
}

/// A tone that dies away, added to the sound. Each sample follows from the two before it.
private func ringing(
  _ frequency: Double, _ loud: Double, dies: Double, from first: Int, _ count: Int, side: Double, rise: Int,
  into sound: inout Sides
) {
  guard frequency < 9_000 else { return }
  let (turn, less) = (2 * Double.pi * frequency / Music.rate, exp(-1 / (dies * Music.rate)))
  let (one, two) = (2 * less * cos(turn), less * less)
  var (before, now) = (-sin(turn) / less, 0.0)
  let ending = min(count, 480)
  for at in 0..<count {
    var value = now * loud
    if at < rise { value *= Double(at) / Double(rise) }
    if at > count - ending { value *= Double(count - at) / Double(ending) }
    sound.add(value, at: first + at, side: side)
    (before, now) = (now, one * now - two * before)
  }
}

/// A soft bell. Its upper tones die away first, and sooner on high notes.
private func pluck(_ note: Note, _ beat: Double, ring: Double, side: Double, loud: Double, into sound: inout Sides) {
  let frequency = hertz(note.pitch)
  let dies = ring * pow(440 / frequency, 0.4)
  for (tone, share, sooner) in [(1.0, 1.0, 1.0), (2.0, 0.45, 0.6), (3.0, 0.2, 0.4), (4.02, 0.12, 0.25), (6.05, 0.05, 0.1)] {
    guard let (first, count) = span(note.beat * beat, 5 * dies * sooner, sound.left.count) else { return }
    ringing(
      frequency * tone, loud * note.loud * share, dies: dies * sooner, from: first, count, side: side, rise: 240,
      into: &sound)
  }
}

private func low(_ note: Note, _ beat: Double, loud: Double, into sound: inout Sides) {
  let held = note.beats * beat
  for (tone, share) in [(1.0, 1.0), (2.0, 0.4), (3.0, 0.12)] {
    guard let (first, count) = span(note.beat * beat, held + 0.15, sound.left.count) else { return }
    let turn = 2 * Double.pi * hertz(note.pitch) * tone / Music.rate
    for at in 0..<count {
      let moment = Double(at) / Music.rate
      let shape = min(1, moment / 0.02) * min(1, max(0, held + 0.15 - moment) / 0.15) * exp(-moment / 1.8)
      sound.add(sin(turn * Double(at)) * shape * share * note.loud * loud, at: first + at, side: 0)
    }
  }
}

/// A soft drum: a low tone that falls.
private func kick(_ start: Double, into sound: inout Sides) {
  guard let (first, count) = span(start, 0.3, sound.left.count) else { return }
  var turn = 0.0
  for at in 0..<count {
    let moment = Double(at) / Music.rate
    turn += 2 * .pi * (48 + 70 * exp(-moment / 0.03)) / Music.rate
    let shape = min(1, moment / 0.003) * exp(-moment / 0.08) * min(1, Double(count - at) / 480)
    sound.add(sin(turn) * shape * 0.26, at: first + at, side: 0)
  }
}

/// Seeds in a shaker: a breath of high noise.
private func shaker(_ start: Double, loud: Double, into sound: inout Sides, _ chance: inout Chance) {
  guard let (first, count) = span(start, 0.09, sound.left.count) else { return }
  var (slow, soft) = (0.0, 0.0)
  for at in 0..<count {
    let moment = Double(at) / Music.rate
    let noise = Double(Int64(bitPattern: chance.next())) / Double(Int64.max)
    slow += 0.45 * (noise - slow)  // what is below about 4 kHz, which is taken away
    soft += 0.6 * (noise - slow - soft)
    let shape = min(1, moment / 0.012) * exp(-moment / 0.022) * min(1, Double(count - at) / 480)
    sound.add(soft * shape * loud, at: first + at, side: 0.25)
  }
}

/// The sound of a room: echoes that come back again and again, each duller than the last.
private func echoes(of sound: Sides) -> Sides {
  let count = sound.left.count
  var room = Sides(count)
  func side(_ more: Int) -> [Double] {
    var made = [Double](repeating: 0, count: count)
    for length in [1687, 1931, 2203, 2473] {
      var line = [Double](repeating: 0, count: length + more)
      var (place, dull) = (0, 0.0)
      for at in 0..<count {
        let back = line[place]
        made[at] += back * 0.25
        dull += 0.55 * (back - dull)
        line[place] = (sound.left[at] + sound.right[at]) / 2 + dull * 0.82
        place = place + 1 == line.count ? 0 : place + 1
      }
    }
    for length in [557, 211] {
      var line = [Double](repeating: 0, count: length + more)
      var place = 0
      for at in 0..<count {
        let back = line[place]
        let given = made[at] + 0.5 * back
        line[place] = given
        made[at] = back - 0.5 * given
        place = place + 1 == line.count ? 0 : place + 1
      }
    }
    return made
  }
  (room.left, room.right) = (side(0), side(31))
  return room
}

/// Take away what is too low to be heard, twice over.
private func withoutRumble(_ sound: inout [Double]) {
  let keep = exp(-2 * .pi * 28 / Music.rate)
  for _ in 0..<2 {
    var (before, now) = (0.0, 0.0)
    for at in 0..<sound.count {
      now = keep * (now + sound[at] - before)
      before = sound[at]
      sound[at] = now
    }
  }
}
