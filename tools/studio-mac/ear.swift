// Writes down what is said in a sound file, with the transcriber built into this Mac.
@preconcurrency import AVFoundation
import Foundation
import Speech

struct Ear: StudioTool {
  struct Order: Decodable {
    let sound: String
    let language: String
  }
  struct Settings: Codable { let language: String }
  struct Answer: Codable {
    let text: String
    let language: String
  }

  static let longest = 900.0  // it listens some twenty times faster than speech, and must answer within 3 minutes

  func card() async -> ToolCard {
    ToolCard(
      tool_id: "mac-ear", version: "1", name: "The Mac's own transcriber", ability: "ear",
      limits: Limits(max_seconds: Self.longest, languages: baseLanguages(await installed())))
  }

  func obstacle() async -> Refusal? {
    if !SpeechTranscriber.isAvailable { return Refusal("This Mac cannot write down speech by itself.") }
    return await installed().isEmpty ? Refusal("No language for writing down speech is installed on this Mac.") : nil
  }

  func plan(_ order: Order) async throws -> Option<Settings> {
    guard let language = closest(to: order.language, among: await installed()) else {
      throw Refusal("Writing down \(nameOf(order.language)) is not installed on this Mac.")
    }
    _ = try open(order.sound)
    return Option(settings: Settings(language: language), differs: [])
  }

  func make(_ order: Order, _ settings: Settings, in folder: URL, as name: String) async throws -> Made<Answer> {
    let sound = try open(order.sound)
    guard await installed().contains(settings.language) else {
      throw Refusal("Writing down \(nameOf(settings.language)) is not installed on this Mac any more.")
    }
    let text = try await within(170, "The transcriber did not finish in time.") {
      try await heard(in: sound, as: settings.language)
    }
    return Made(answer: Answer(text: text, language: settings.language))
  }

  private func installed() async -> [String] {
    await SpeechTranscriber.installedLocales.map { $0.identifier(.bcp47) }
  }

  private func open(_ path: String) throws -> AVAudioFile {
    guard let sound = try? AVAudioFile(forReading: URL(fileURLWithPath: path)), sound.length > 0 else {
      throw Refusal("This sound file cannot be opened on this Mac, or has no sound in it.")
    }
    guard Double(sound.length) / sound.fileFormat.sampleRate <= Self.longest else {
      throw Refusal("It can listen to at most 15 minutes of sound at a time.")
    }
    return sound
  }
}

private func heard(in sound: AVAudioFile, as language: String) async throws -> String {
  let transcriber = SpeechTranscriber(locale: Locale(identifier: language), preset: .transcription)
  let analyzer = SpeechAnalyzer(modules: [transcriber])
  async let text = transcriber.results.reduce(into: "") { $0 += String($1.text.characters) }
  if let end = try await analyzer.analyzeSequence(from: sound) {
    try await analyzer.finalizeAndFinish(through: end)
  } else {
    await analyzer.cancelAndFinishNow()
  }
  return try await text.trimmingCharacters(in: .whitespacesAndNewlines)
}
