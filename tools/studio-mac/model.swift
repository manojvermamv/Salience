// Asking the language model built into this Mac, for the eye and the writer.
import Foundation
import FoundationModels

/// Why the model cannot be used on this Mac now, or nil when it can.
func modelObstacle() -> Refusal? {
  switch SystemLanguageModel.default.availability {
  case .available: nil
  case .unavailable(.deviceNotEligible): Refusal("This Mac cannot run Apple's on-device model.")
  case .unavailable(.appleIntelligenceNotEnabled): Refusal("Apple Intelligence is turned off in System Settings.")
  case .unavailable(.modelNotReady): Refusal("Apple's on-device model is still being downloaded.", again: .later)
  case .unavailable: Refusal("Apple's on-device model is not available.")
  }
}

/// The most likely answer each time, so that the same question gets the same answer.
func steady(_ longest: Int) -> GenerationOptions {
  GenerationOptions(samplingMode: .greedy, maximumResponseTokens: longest)
}

/// Text on one line, so that what is given cannot lay itself out as a new instruction.
func oneLine(_ text: String) -> String {
  text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
}

/// Do something with the model. What goes wrong becomes a sentence: `never` when the model declines what it was given,
/// which it would do again, and `later` when it was busy or failed.
func asking<Answer: Sendable>(
  _ patience: Double, _ work: @escaping @Sendable () async throws -> Answer
) async throws -> Answer {
  try await within(patience, "The model on this Mac took too long to answer.") {
    do {
      return try await work()
    } catch let error as LanguageModelError {
      switch error {
      case .contextSizeExceeded: throw Refusal("This is more than the model on this Mac can take in at once.")
      case .guardrailViolation, .refusal: throw Refusal("The model on this Mac declined to answer about this.")
      default: throw noAnswer(error)
      }
    } catch let refusal as Refusal {
      throw refusal
    } catch { throw noAnswer(error) }  // such as an answer that breaks off and cannot be read
  }
}

/// The same, for a question that has to be answered before a moment.
func asking<Answer: Sendable>(
  until end: ContinuousClock.Instant, _ work: @escaping @Sendable () async throws -> Answer
) async throws -> Answer {
  let left = (end - .now) / .seconds(1)
  if left < 1 { throw Refusal("There was no time left to ask the model on this Mac.", again: .later) }
  return try await asking(min(left, 90), work)
}

private func noAnswer(_ error: any Error) -> Refusal {
  note(error)
  return Refusal("The model on this Mac gave no clear answer.", again: .later)
}
