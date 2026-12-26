// Speaks a text with one of this Mac's own voices, and says when each word is heard.
@preconcurrency import AVFoundation
import Accelerate
import Foundation
import NaturalLanguage

struct Voice: StudioTool {
  struct Order: Decodable {
    let text: String
    let language: String
    let voice: String?
    let manner: String
    let speed: Double
    let before: String
    let after: String
  }
  struct Settings: Codable {
    let voice: String
    let speed: Double
  }

  static let speeds = 0.8...1.2
  static let rate = 48_000.0

  /// Every voice but the copies of a real person's own, which the studio does not use.
  let installed = AVSpeechSynthesisVoice.speechVoices().filter { !$0.voiceTraits.contains(.isPersonalVoice) }

  func card() async -> ToolCard {
    ToolCard(
      tool_id: "mac-voice", version: "1", name: "The Mac's own voice", ability: "voice",
      limits: Limits(
        languages: baseLanguages(installed.map(\.language)), speed: [Self.speeds.lowerBound, Self.speeds.upperBound],
        word_times: true))
  }

  func obstacle() async -> Refusal? {
    installed.isEmpty ? Refusal("No voice is installed on this Mac.") : nil
  }

  func plan(_ order: Order) async throws -> Option<Settings> {
    guard order.text.contains(where: { $0.isLetter || $0.isNumber }) else {
      throw Refusal("There is nothing in this text that can be spoken.")
    }
    guard Self.speeds.contains(order.speed) else {
      throw Refusal("It speaks at 0.8 to 1.2 times a voice's own speed, not at \(order.speed.formatted()) times.")
    }
    let voice = try voice(for: order)
    var differs: [String] = []
    if !order.before.isEmpty || !order.after.isEmpty {
      differs.append("It speaks this text by itself, whatever is said before and after.")
    }
    if !order.manner.isEmpty { differs.append("It cannot change its manner of speaking, so that is left out.") }
    if withoutPictures(order.text) != order.text { differs.append("It does not speak emoji.") }
    if let wanted = order.voice, wanted != voice.identifier, voice.name.lowercased() != wanted.lowercased() {
      differs.append("This Mac now has the voice \(voice.name) in another size, which can sound a little different.")
    }
    if closest(to: order.language, among: [voice.language]) == nil {
      differs.append("The voice \(voice.name) is made for \(nameOf(voice.language)), not \(nameOf(order.language)).")
    } else if order.voice == nil, order.language.contains("-"), !sameRegion(order.language, voice.language) {
      differs.append("No voice for \(nameOf(order.language)) is installed, so it is \(nameOf(voice.language)).")
    }
    return Option(settings: Settings(voice: voice.identifier, speed: order.speed), differs: differs)
  }

  private func voice(for order: Order) throws -> AVSpeechSynthesisVoice {
    if let wanted = order.voice { return try installed(wanted) }
    let serious = installed.filter { !$0.voiceTraits.contains(.isNoveltyVoice) }  // the others sing, or are bells
    guard let language = closest(to: order.language, among: serious.map(\.language)) else {
      throw Refusal("No voice for \(nameOf(order.language)) is installed on this Mac.")
    }
    // The best quality first. Among equals, Apple's natural voices sound better than its older ones.
    func kind(_ voice: AVSpeechSynthesisVoice) -> Int {
      voice.identifier.contains(".voice.compact.") ? 0 : voice.identifier.hasPrefix("com.apple.voice.") ? 1 : 2
    }
    return serious.filter { $0.language == language }.min {
      (-$0.quality.rawValue, kind($0), $0.identifier) < (-$1.quality.rawValue, kind($1), $1.identifier)
    }!
  }

  /// The voice with this identifier, never another one. macOS keeps a voice in one of several sizes, each with an
  /// identifier of its own, and changes the size by itself soon after the voice was first used. It is still the voice.
  private func installed(_ identifier: String) throws -> AVSpeechSynthesisVoice {
    func withoutSize(_ identifier: String) -> String {
      identifier.replacing(/^com\.apple\.voice\.[a-z-]+\./, with: "com.apple.voice.")
    }
    guard
      let voice = installed.first(where: { $0.identifier == identifier })
        ?? installed.first(where: { withoutSize($0.identifier) == withoutSize(identifier) })
        ?? installed.first(where: { $0.name.lowercased() == identifier.lowercased() })  // as a person calls it: "Lekha"
    else { throw Refusal("The voice \(identifier.prefix(200)) is not installed on this Mac.") }
    return voice
  }

  func make(_ order: Order, _ settings: Settings, in folder: URL, as name: String) async throws -> Made<NoAnswer> {
    let voice = try installed(settings.voice)
    let text = withoutPictures(order.text)
    let spoken = try await within(120, "The voice did not finish speaking in time.") {
      try await speak(text, voice)
    }
    guard spoken.samples.contains(where: { abs($0) > 0.001 }) else {
      throw Refusal("The voice \(voice.name) gave no sound for this text.")
    }
    let words = wordTimes(of: spoken, in: order.text)
    let sound = try resampled(
      stretched(spoken.samples, by: settings.speed, spoken.rate), from: spoken.rate, to: Self.rate)
    let file = folder.appending(path: "\(name).wav")
    try save(wav(sound, rate: Int(Self.rate)), to: file)
    func milliseconds(_ sample: Int) -> Int {
      Int((Double(sample) / spoken.rate / settings.speed * 1000).rounded())
    }
    return Made(
      files: [MadeFile(path: file.path, media_type: "audio/wav")],
      words: words.map { WordTime(text: $0.text, start_ms: milliseconds($0.start), end_ms: milliseconds($0.end)) })
  }
}

/// The text with spaces in place of emoji, which a voice would read out by name. Every other letter keeps its place.
func withoutPictures(_ text: String) -> String {
  String(
    text.flatMap { character -> [Character] in
      let picture = character.unicodeScalars.contains {
        $0.properties.isEmojiPresentation || $0.value == 0xFE0F || $0.properties.isEmojiModifier
      }
      return picture && !character.isNumber ? Array(repeating: " ", count: character.utf16.count) : [character]
    })
}

// --- Speaking

struct Spoken: Sendable {
  struct Mark: Sendable {
    let place: Range<Int>  // where in the text, in UTF-16 units
    let sample: Int
  }
  var samples: [Float] = []
  var rate = 0.0
  var marks: [Mark] = []
}

/// Speak a text. The voice gives its word marks from the start of a stretch of its own, and starts a new stretch after
/// some twenty seconds without saying where. So a text with more than one stretch is spoken again, each part by itself.
func speak(_ text: String, _ voice: AVSpeechSynthesisVoice) async throws -> Spoken {
  let whole = try await Speaker().speak(text, voice)
  let restarts = zip(whole.marks, whole.marks.dropFirst()).filter { $1.sample < $0.sample }.map(\.1.place.lowerBound)
  if restarts.isEmpty { return whole }
  let units = Array(text.utf16)
  var joined = Spoken(rate: whole.rate)
  for (from, to) in zip([0] + restarts, restarts + [units.count]) where from < to {
    guard to - from < units.count else { throw Refusal("The voice gave no usable word times for this text.") }
    let part = try await speak(String(decoding: units[from..<to], as: UTF16.self), voice)
    let before = joined.samples.count
    joined.marks += part.marks.map {
      .init(place: $0.place.lowerBound + from..<$0.place.upperBound + from, sample: $0.sample + before)
    }
    joined.samples += part.samples
  }
  return joined
}

/// Collects what the synthesiser hands over for one text. Its calls all come on the main queue.
private final class Speaker: NSObject, AVSpeechSynthesizerDelegate, @unchecked Sendable {
  private let synthesizer = AVSpeechSynthesizer()
  private var spoken = Spoken()
  private var finished: CheckedContinuation<Spoken, Never>?

  @MainActor func speak(_ text: String, _ voice: AVSpeechSynthesisVoice) async throws -> Spoken {
    let utterance = AVSpeechUtterance(string: text)
    utterance.voice = voice
    synthesizer.delegate = self
    return await withCheckedContinuation { continuation in
      finished = continuation
      synthesizer.write(utterance, toBufferCallback: { self.take($0) }, toMarkerCallback: { self.take($0) })
    }
  }

  private func take(_ buffer: AVAudioBuffer) {
    guard let buffer = buffer as? AVAudioPCMBuffer, buffer.frameLength > 0 else { return }
    spoken.rate = buffer.format.sampleRate
    if let floats = buffer.floatChannelData {
      spoken.samples += UnsafeBufferPointer(start: floats[0], count: Int(buffer.frameLength))
    } else if let whole = buffer.int16ChannelData {
      spoken.samples += UnsafeBufferPointer(start: whole[0], count: Int(buffer.frameLength)).map { Float($0) / 32_768 }
    }
  }

  private func take(_ markers: [AVSpeechSynthesisMarker]) {
    for marker in markers where marker.mark == .word && marker.textRange.location != NSNotFound {
      // The offset is in bytes of 32-bit samples, whatever the buffers hold.
      let place = marker.textRange.location..<NSMaxRange(marker.textRange)
      spoken.marks.append(.init(place: place, sample: Int(marker.byteSampleOffset) / 4))
    }
  }

  func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) { finish() }
  func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didCancel utterance: AVSpeechUtterance) { finish() }

  private func finish() {
    finished?.resume(returning: spoken)
    finished = nil
  }
}

// --- Word times

struct SpokenWord {
  let text: String
  let start: Int  // in samples
  let end: Int
}

/// When each word of the text is heard. The voice can put one mark on several words, as on "March 2024" and on
/// "$3.2 million"; these share the time until the next mark, by about how long each takes to say.
func wordTimes(of spoken: Spoken, in text: String) -> [SpokenWord] {
  let units = Array(text.utf16)
  let places = wordPlaces(in: text)
  var starts = [Int?](repeating: nil, count: places.count)
  for mark in spoken.marks {
    // A mark on words that were marked before is for the next one of them: "May" and "2021" of "May 2021".
    if let word = places.indices.first(where: { places[$0].overlaps(mark.place) && starts[$0] == nil }) {
      starts[word] = mark.sample
    }
  }
  var words: [(text: String, start: Int?)] = []
  for (index, place) in places.enumerated() {
    let word = String(decoding: units[place], as: UTF16.self)
    // A sign alone, as a dash, is marked where the word after it is, and then it is not heard.
    let isHeard = starts[index].map { start in
      starts[(index + 1)...].lazy.compactMap { $0 }.first.map { $0 > start } ?? true
    }
    if word.contains(where: { $0.isLetter || $0.isNumber }) || isHeard == true { words.append((word, starts[index])) }
  }

  let sound = Loudness(spoken.samples, rate: spoken.rate)
  var timed: [SpokenWord] = []
  var index = 0
  while index < words.count {
    let mark = words[index].start ?? timed.last?.end ?? 0
    var next = index + 1
    while next < words.count, words[next].start.map({ $0 <= mark }) ?? true { next += 1 }
    // The marks are up to a tenth of a second off beside a pause, where the sound itself shows the start and the end.
    let start = max(sound.onset(near: mark), timed.last?.end ?? 0)
    let after = next < words.count ? sound.onset(near: words[next].start!) : spoken.samples.count
    let end = max(start, sound.lastHeard(from: start, to: after))
    let lengths = words[index..<next].map { Double(spokenLength($0.text)) }
    let whole = lengths.reduce(0, +)
    var before = 0.0
    for (word, length) in zip(words[index..<next], lengths) {
      let from = start + Int(Double(end - start) * before / whole)
      before += length
      timed.append(SpokenWord(text: word.text, start: from, end: start + Int(Double(end - start) * before / whole)))
    }
    index = next
  }
  return timed
}

/// About how many letters are said: a figure takes a word of its own.
private func spokenLength(_ word: String) -> Int {
  max(1, word.reduce(0) { $0 + ($1.isNumber ? 4 : $1.isLetter ? 1 : 0) })
}

/// The words of a text as people count them: between spaces, or for a script without spaces as its readers would.
func wordPlaces(in text: String) -> [Range<Int>] {
  var places: [Range<Int>] = []
  for match in text.matches(of: /\S+/) {
    let from = match.range.lowerBound.utf16Offset(in: text)
    if match.output.unicodeScalars.contains(where: isWrittenWithoutSpaces) {
      let tokenizer = NLTokenizer(unit: .word)
      let piece = String(match.output)
      tokenizer.string = piece
      let inside = tokenizer.tokens(for: piece.startIndex..<piece.endIndex).map {
        from + $0.lowerBound.utf16Offset(in: piece)..<from + $0.upperBound.utf16Offset(in: piece)
      }
      places += inside
    } else {
      places.append(from..<match.range.upperBound.utf16Offset(in: text))
    }
  }
  return places
}

func isWrittenWithoutSpaces(_ scalar: Unicode.Scalar) -> Bool {
  switch scalar.value {
  case 0x0E00...0x0EFF, 0x1000...0x109F, 0x1780...0x17FF: true  // Thai, Lao, Burmese, Khmer
  case 0x3040...0x30FF, 0x3400...0x4DBF, 0x4E00...0x9FFF, 0x20000...0x2FFFF: true  // Japanese, Chinese
  default: false
  }
}

/// How loud a sound is in steps of 5 milliseconds, to see where speech starts and stops.
struct Loudness {
  private let step: Int
  private let heard: [Bool]

  init(_ samples: [Float], rate: Double) {
    let step = max(1, Int(rate * 0.005))
    let levels = stride(from: 0, to: samples.count, by: step).map { from in
      vDSP.maximumMagnitude(samples[from..<min(from + step, samples.count)])
    }
    let quiet = 0.015 * (levels.max() ?? 0)
    self.step = step
    heard = levels.map { $0 > quiet }
  }

  /// Where the word marked here is first heard. Moves only across silence: forward out of a pause that the mark is in,
  /// or back to the end of a pause just before it.
  func onset(near sample: Int) -> Int {
    let mark = min(sample / step, heard.count - 1)
    guard mark >= 0 else { return sample }
    if !heard[mark] {
      let next = heard[mark...].firstIndex(of: true) ?? mark
      return (next - mark) * step <= step * 40 ? next * step : sample
    }
    var first = mark
    while first > 0, heard[first - 1], mark - first < 14 { first -= 1 }
    let isAfterPause = first > 0 && !heard[first - 1] && heard[max(0, first - 6)..<first].allSatisfy { !$0 }
    return isAfterPause ? first * step : sample
  }

  /// The end of the last sound in a stretch.
  func lastHeard(from start: Int, to end: Int) -> Int {
    let stretch = min(start / step, heard.count)..<min((end + step - 1) / step, heard.count)
    guard let last = heard[stretch].lastIndex(of: true) else { return end }
    return min((last + 1) * step, end)
  }
}

// --- Sound

/// Faster or slower speech at the same pitch, by laying short pieces over one another where they fit best. The voice's
/// own speed setting moves in steps of 4 percent, and then the length and the word times could not be promised.
func stretched(_ sound: [Float], by speed: Double, _ rate: Double) -> [Float] {
  guard abs(speed - 1) > 0.0005 else { return sound }
  let half = Int(rate * 0.015)  // a piece is 30 milliseconds, two of a deep voice's waves
  let reach = Int(rate * 0.008)
  let window = vDSP.window(
    ofType: Float.self, usingSequence: .hanningDenormalized, count: 2 * half, isHalfWindow: false)
  let margin = half + reach
  let source = [Float](repeating: 0, count: margin) + sound + [Float](repeating: 0, count: margin + 2 * half)
  let length = Int((Double(sound.count) / speed).rounded())
  var result = [Float](repeating: 0, count: length + 2 * half)
  var place = margin - half  // the piece taken last
  for start in stride(from: 0, through: length, by: half) {
    let wanted = margin - half + Int(Double(start) * speed)
    if start > 0 {
      // What would follow the last piece by itself; the best new piece is the one most like it.
      let follow = min(place + half, source.count - 2 * half)
      let from = max(0, min(wanted - reach, source.count - 2 * half - 2 * reach))
      let fits = vDSP.correlate(
        source[from..<from + 2 * half + 2 * reach], withKernel: source[follow..<follow + 2 * half])
      place = from + (fits.indices.max { fits[$0] < fits[$1] } ?? reach)
    } else {
      place = wanted
    }
    let piece = vDSP.multiply(source[place..<place + 2 * half], window)
    vDSP.add(
      result[start..<min(start + 2 * half, result.count)], piece.prefix(result.count - start),
      result: &result[start..<min(start + 2 * half, result.count)])
  }
  return Array(result[half..<half + length])
}

func resampled(_ sound: [Float], from: Double, to: Double) throws -> [Float] {
  if from == to { return sound }
  let broken = Refusal("The speech could not be brought to 48 kHz.", again: .later)
  guard let input = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: from, channels: 1, interleaved: false),
    let output = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: to, channels: 1, interleaved: false),
    let converter = AVAudioConverter(from: input, to: output),
    let given = AVAudioPCMBuffer(pcmFormat: input, frameCapacity: AVAudioFrameCount(sound.count)),
    let made = AVAudioPCMBuffer(
      pcmFormat: output, frameCapacity: AVAudioFrameCount(Double(sound.count) * to / from) + 4096)
  else { throw broken }
  sound.withUnsafeBufferPointer { given.floatChannelData![0].update(from: $0.baseAddress!, count: sound.count) }
  given.frameLength = AVAudioFrameCount(sound.count)
  converter.sampleRateConverterAlgorithm = AVSampleRateConverterAlgorithm_Mastering
  converter.sampleRateConverterQuality = AVAudioQuality.max.rawValue
  nonisolated(unsafe) var left: AVAudioPCMBuffer? = given
  var problem: NSError?
  converter.convert(to: made, error: &problem) { _, status in
    defer { left = nil }
    status.pointee = left == nil ? .endOfStream : .haveData
    return left
  }
  guard problem == nil, made.frameLength > 0 else { throw broken }
  return Array(UnsafeBufferPointer(start: made.floatChannelData![0], count: Int(made.frameLength)))
}

/// A 16-bit WAV file. With more channels than one, `sound` has a sample of each in turn.
func wav(_ sound: [Float], rate: Int, channels: Int = 1) -> Data {
  let samples = sound.map { Int16((max(-1, min(1, $0)) * 32_767).rounded()).littleEndian }
  let bytes = samples.withUnsafeBytes { Data($0) }
  func number<Number: FixedWidthInteger>(_ value: Number) -> Data {
    withUnsafeBytes(of: value.littleEndian) { Data($0) }
  }
  var file = Data("RIFF".utf8) + number(UInt32(36 + bytes.count)) + Data("WAVEfmt ".utf8)
  file += number(UInt32(16)) + number(UInt16(1)) + number(UInt16(channels))  // plain samples
  file += number(UInt32(rate)) + number(UInt32(rate * 2 * channels)) + number(UInt16(2 * channels))
  file += number(UInt16(16))
  file += Data("data".utf8) + number(UInt32(bytes.count)) + bytes
  return file
}
