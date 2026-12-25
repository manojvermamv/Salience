// The shapes of `salience.studio.contracts` that these tools use. A missing field there means its default.
import CryptoKit
import Foundation

struct Limits: Encodable {
  var max_seconds: Double?
  var max_characters: Int?
  var languages: [String] = []
  var speed: [Double]?
  var word_times = false
}

struct ToolCard: Encodable {
  struct Charge: Encodable { let kind = "free" }
  let contract_version = "ToolCard@v1"
  let tool_id: String
  let version: String
  let name: String
  let ability: String
  var origin: String?  // what a shot or music is; the others have none
  var limits = Limits()
  let charge = Charge()
  // A job has ended when `start` returns, so there is never one left to stop.
  let cancel = "never"
  // A finished job is written down in its folder, and one that was cut short is simply made again.
  let same_key_same_job = true
}

struct Option<Settings: Codable>: Codable {
  var settings: Settings
  var price_micros = 0
  var differs: [String] = []

  init(settings: Settings, differs: [String]) {
    self.settings = settings
    self.differs = differs
  }

  // Only what `start` needs is read back.
  init(from decoder: any Decoder) throws {
    settings = try decoder.container(keyedBy: CodingKeys.self).decode(Settings.self, forKey: .settings)
  }
}

struct Plan<Settings: Codable>: Encodable {
  var options: [Option<Settings>] = []
  var why_not: String?
  var ask_again = false
}

struct WordTime: Codable, Sendable {
  let text: String
  let start_ms: Int
  let end_ms: Int
}

struct MadeFile: Codable, Sendable {
  let path: String
  let media_type: String
}

struct Job<Answer: Codable>: Codable {
  let job_id: String
  let state: String
  var files: [MadeFile] = []
  var words: [WordTime] = []
  var answer: Answer?
  var charged_micros = 0
  var reason: String?
  var again: String?
}

/// What a tool made. Files are already in the job's folder.
struct Made<Answer: Codable & Sendable>: Sendable {
  var files: [MadeFile] = []
  var words: [WordTime] = []
  var answer: Answer?
}

/// For a tool whose result is its files.
struct NoAnswer: Codable, Sendable {}

struct PictureFile: Decodable {
  let path: String
}

/// Why something was not done, as a sentence for a person, and whether trying it again could go better.
struct Refusal: Error {
  enum Again: String { case now, later, never }
  let sentence: String
  let again: Again

  init(_ sentence: String, again: Again = .never) {
    self.sentence = sentence
    self.again = again
  }
}

/// One of the six. `plan` and `make` throw a `Refusal` for whatever they cannot do.
protocol StudioTool {
  associatedtype Order: Decodable & Sendable
  associatedtype Settings: Codable & Sendable
  associatedtype Answer: Codable & Sendable
  func card() async -> ToolCard
  /// Why it cannot be used on this Mac now, or nil when it can.
  func obstacle() async -> Refusal?
  func plan(_ order: Order) async throws -> Option<Settings>
  /// Files go into the folder, each with a name that begins with `name`, so that no job takes another one's place.
  func make(_ order: Order, _ settings: Settings, in folder: URL, as name: String) async throws -> Made<Answer>
}

/// Write a file whole or not at all.
func save(_ data: Data, to file: URL) throws {
  do {
    try data.write(to: file, options: .atomic)
  } catch CocoaError.fileWriteOutOfSpace {
    throw Refusal("There is not enough room on the disk to keep the file.", again: .later)
  } catch {
    throw Refusal("The file could not be written to the studio's folder.", again: .later)
  }
}

/// Do something that may hang, for at most this long.
func within<Result: Sendable>(
  _ seconds: Double, _ sentence: String, _ work: @escaping @Sendable () async throws -> Result
) async throws -> Result {
  let (results, first) = AsyncThrowingStream.makeStream(of: Result.self)
  let task = Task {
    do { first.yield(try await work()) } catch { first.finish(throwing: error) }
  }
  let timer = Task {
    // On time: by default a long sleep may end seconds late.
    try? await Task.sleep(for: .seconds(seconds), tolerance: .zero)
    first.finish(throwing: Refusal(sentence, again: .later))
  }
  defer {
    task.cancel()
    timer.cancel()
  }
  for try await result in results { return result }
  throw Refusal(sentence, again: .later)
}

// --- Languages

/// The one of these languages that fits best: the very same, else the same language as most people who speak it do.
func closest(to wanted: String, among all: [String]) -> String? {
  let asked = Locale.Language(identifier: wanted)
  let same = all.filter { Locale.Language(identifier: $0).languageCode == asked.languageCode }
  let likely = Locale.Language(identifier: asked.maximalIdentifier)
  func far(_ identifier: String) -> Int {
    let other = Locale.Language(identifier: Locale.Language(identifier: identifier).maximalIdentifier)
    return (other.script == likely.script ? 0 : 2) + (other.region == likely.region ? 0 : 1)
  }
  return same.min { (far($0), $0) < (far($1), $1) }
}

func sameRegion(_ one: String, _ other: String) -> Bool {
  Locale.Language(identifier: one).maximalIdentifier == Locale.Language(identifier: other).maximalIdentifier
}

/// "German", or "English (United Kingdom)".
func nameOf(_ language: String) -> String {
  Locale(identifier: "en").localizedString(forIdentifier: language) ?? language
}

/// The languages without their regions, as a card lists them.
func baseLanguages(_ all: [String]) -> [String] {
  Set(all.compactMap { Locale.Language(identifier: $0).languageCode?.identifier }).sorted()
}

func fingerprint(_ text: String) -> String {
  SHA256.hash(data: Data(text.utf8)).prefix(12).map { String(format: "%02x", $0) }.joined()
}

/// Leave a trace of a failure that no sentence tells about: which one it is and what is under it, but not its text,
/// since that can hold what was given.
func note(_ error: any Error) {
  var trace: [String] = []
  var next: (any Error)? = error
  while let one = next, trace.count < 5 {
    let known = one as NSError
    trace.append("\(type(of: one)) \(known.domain) \(known.code)")
    next = known.userInfo[NSUnderlyingErrorKey] as? any Error ?? known.underlyingErrors.first
  }
  FileHandle.standardError.write(Data((trace.joined(separator: " < ") + "\n").utf8))
}
