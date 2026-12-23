// Whether lettering was laid over a clip: captions, a name strip, a station's mark, a title card. A sign or a label on
// a real thing moves with the picture, and lettering laid over it does not.
import CoreGraphics
import Foundation
import Vision

enum Overlay: String, Codable, Sendable { case none, seen, unclear }

/// The lettering in one picture, and the picture itself in grey to see what changes around it.
struct Lettered {
  struct Line {
    let text: String
    let box: CGRect  // in shares of the picture, from the bottom left
  }
  let lines: [Line]
  let gray: Gray

  init(_ image: CGImage) throws {
    lines = try lettering(in: image).compactMap { found in
      guard let best = found.topCandidates(1).first, best.confidence >= 0.3 else { return nil }
      let text = best.string.lowercased().filter { $0.isLetter || $0.isNumber }
      // Cut off by the edge of the picture, its end stays there while the rest moves out.
      let isWhole = found.boundingBox.minX > 0.01 && found.boundingBox.maxX < 0.99
      return text.count > 1 && isWhole ? Line(text: text, box: found.boundingBox) : nil
    }
    gray = Gray(image)
  }
}

/// Everything written in a picture. That it cannot be read is not the same as that nothing is written. The neural
/// engine now and then fails for the whole life of a program, and then the processor does the same work.
func lettering(in image: CGImage) throws -> [VNRecognizedTextObservation] {
  func read(onProcessor: Bool) throws -> [VNRecognizedTextObservation] {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.automaticallyDetectsLanguage = true
    if onProcessor {
      for (stage, devices) in try request.supportedComputeStageDevices {
        for case .cpu(let processor) in devices { request.setComputeDevice(.cpu(processor), for: stage) }
      }
    }
    try VNImageRequestHandler(cgImage: image).perform([request])
    return request.results ?? []
  }
  do { return try read(onProcessor: false) } catch { note(error) }
  do { return try read(onProcessor: true) } catch {
    note(error)
    throw Refusal("This Mac could not look for writing in a picture.", again: .later)
  }
}

/// `seen` when lettering stays where it is while the picture around it changes, when its words change in one place, or
/// when it stands on a picture in which nothing changes at all, as on a card. `unclear` when there is lettering and
/// nothing shows what it is on. `none` means no lettering: a mark without letters is not noticed.
func overlay(in pictures: [Lettered]) -> Overlay {
  if pictures.count < 2 { return pictures.first?.lines.isEmpty == true ? .none : .unclear }
  var isUnclear = false
  for (index, one) in pictures.enumerated() {
    let others = pictures.enumerated().filter { $0.offset != index }
    for line in one.lines {
      func same(in other: Lettered) -> Lettered.Line? {
        other.lines.filter { likeness($0.text, line.text) >= 0.7 }
          .min { distance($0.box, line.box) < distance($1.box, line.box) }
      }
      let found = others.compactMap { other in same(in: other.element).map { (picture: other.element, line: $0) } }
      // Read only once, it can be a pattern that looked like letters.
      if found.isEmpty { continue }
      // It moved, so it is on something in the picture. A name strip moves too, but only while it comes and goes.
      let apart = found.map { distance($0.line.box, line.box) }
      let stays = apart.count { $0 <= 0.006 }
      if stays < 2 && pictures.count > 3 || stays <= apart.count(where: { $0 > 0.012 }) { continue }
      isUnclear = true
      for (_, other) in others {
        if let there = same(in: other) {
          if distance(there.box, line.box) <= 0.006, isLaidOver(line.box.union(there.box), one.gray, other.gray) {
            return .seen
          }
        } else if comesOrGoes(line, one.gray, other.gray) || other.lines.contains(where: { isInstead($0, of: line) }) {
          return .seen
        }
      }
    }
  }
  return isUnclear ? .unclear : .none
}

/// Whether the picture changes around a place where lettering stays the same, or not even a grain of it changes.
private func isLaidOver(_ place: CGRect, _ one: Gray, _ other: Gray) -> Bool {
  let around = place.insetBy(dx: -max(0.06, place.height), dy: -max(0.08, place.height * 1.5))
  let isCard = one.changed(from: other) < 0.0005
  return isCard || one.changed(from: other, in: around, but: place) > 0.5
}

/// Whether lettering comes or goes while the picture around it stays as it was, as a name strip does.
private func comesOrGoes(_ line: Lettered.Line, _ one: Gray, _ other: Gray) -> Bool {
  let around = line.box.insetBy(dx: -0.08, dy: -0.12)
  let place = line.box.insetBy(dx: -0.03, dy: -0.04)
  return line.text.count >= 4 && one.changed(from: other, in: line.box, but: .null) > 0.5
    && one.changed(from: other, in: around, but: place) < 0.2
}

/// How far a line has moved. When only a part of it was read, one of its ends is still where it was.
private func distance(_ one: CGRect, _ other: CGRect) -> Double {
  let across = min(abs(one.minX - other.minX), abs(one.maxX - other.maxX), abs(one.midX - other.midX))
  return max(across, abs(one.midY - other.midY))
}

/// Other words in the same row, just as high, as when a caption changes.
private func isInstead(_ line: Lettered.Line, of other: Lettered.Line) -> Bool {
  line.text.count >= 6 && likeness(line.text, other.text) < 0.4
    && abs(line.box.midY - other.box.midY) < 0.008 && abs(line.box.height - other.box.height) < 0.01
    && (abs(line.box.minX - other.box.minX) < 0.01 || abs(line.box.midX - other.box.midX) < 0.01)
}

/// How much of two texts is the same, by the pairs of letters in them, 0 to 1.
private func likeness(_ one: String, _ other: String) -> Double {
  if one == other { return 1 }
  func pairs(_ text: String) -> Set<String> { Set(zip(text, text.dropFirst()).map { "\($0)\($1)" }) }
  let (mine, theirs) = (pairs(one), pairs(other))
  return mine.isEmpty || theirs.isEmpty
    ? 0 : 2 * Double(mine.intersection(theirs).count) / Double(mine.count + theirs.count)
}
