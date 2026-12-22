// How much moves in a clip by itself, apart from the camera.
import AVFoundation
import Foundation
import Vision
import simd

struct Motion: Codable {
  /// The share of the picture, 0 to 1, that still moved after the camera's own move was taken out.
  let by_itself: Double
  /// How far the camera moves the picture, in picture widths a second.
  let camera: Double
}

struct Clip {
  private static let apart = 0.2  // seconds between two frames that are compared
  private static let mostPairs = 12
  private let frames: AVAssetImageGenerator
  private let seconds: Double

  init(_ path: String) async throws {
    let asset = AVURLAsset(url: URL(fileURLWithPath: path))
    guard let track = try? await asset.loadTracks(withMediaType: .video).first,
      (try? await track.load(.isDecodable)) == true, let length = try? await asset.load(.duration).seconds,
      length.isFinite
    else { throw Refusal("This Mac cannot open the clip. It reads H.264 and HEVC in MP4 or MOV files.") }
    guard length >= 2 * Self.apart else {
      throw Refusal("The clip is too short to see whether anything in it moves.")
    }
    seconds = length
    frames = AVAssetImageGenerator(asset: asset)
    frames.appliesPreferredTrackTransform = true
    frames.requestedTimeToleranceBefore = .zero
    frames.requestedTimeToleranceAfter = .zero
    frames.maximumSize = CGSize(width: 960, height: 960)
  }

  /// The middle one of pairs of frames from all over the clip. So a cut, a flash or a dissolve between two stills,
  /// which change the whole picture for a moment, do not make a slide show look alive.
  func motion() async throws -> Motion {
    let count = max(1, min(Self.mostPairs, Int(seconds / (2 * Self.apart))))
    let room = seconds - Self.apart - 0.05  // the last frame starts a little before the end
    var moves: [Motion] = []
    for number in 0..<count {
      let start = room * (Double(number) + 0.5) / Double(count)
      guard let first = await frame(at: start), let second = await frame(at: start + Self.apart) else { continue }
      moves.append(compared(first, second))
    }
    guard moves.count * 2 >= count else { throw Refusal("Too many of the clip's frames could not be read.") }
    func middle(_ values: [Double]) -> Double { (values.sorted()[(values.count - 1) / 2] * 10_000).rounded() / 10_000 }
    return Motion(by_itself: middle(moves.map(\.by_itself)), camera: middle(moves.map(\.camera)))
  }

  private func frame(at time: Double) async -> Gray? {
    (try? await frames.image(at: CMTime(seconds: time, preferredTimescale: 6000)).image).map(Gray.init)
  }

  /// Line the second frame up with the first in several ways and keep the one that leaves least. Vision finds a small
  /// turn or zoom well but loses its way when the picture jumps, so the shift is taken out first.
  private func compared(_ first: Gray, _ second: Gray) -> Motion {
    var best = (left: first.share(notIn: second, at: matrix_identity_float3x3), move: matrix_identity_float3x3)
    for start in [shift(from: first, to: second), matrix_identity_float3x3] {
      var move = start
      for step in 0..<4 {
        if step > 0 {
          guard let rest = turn(from: first, to: second.moved(by: move)) else { break }
          move = move * rest
        }
        let left = first.share(notIn: second, at: move)
        if left < best.left { best = (left, move) }
      }
      if best.left < 0.001 { break }
    }
    return Motion(by_itself: best.left, camera: first.distance(of: best.move) / Self.apart)
  }

  private func shift(from first: Gray, to second: Gray) -> matrix_float3x3 {
    let request = VNTranslationalImageRegistrationRequest(targetedCGImage: first.image)
    try? VNImageRequestHandler(cgImage: second.image).perform([request])
    var move = matrix_identity_float3x3
    if let found = (request.results?.first as? VNImageTranslationAlignmentObservation)?.alignmentTransform {
      move[2] = SIMD3(Float(found.tx), Float(found.ty), 1)
    }
    return move
  }

  private func turn(from first: Gray, to second: Gray) -> matrix_float3x3? {
    let request = VNHomographicImageRegistrationRequest(targetedCGImage: first.image)
    try? VNImageRequestHandler(cgImage: second.image).perform([request])
    return (request.results?.first as? VNImageHomographicAlignmentObservation)?.warpTransform
  }
}

/// A small grey picture. Places in it are counted from the bottom left, as Vision does.
struct Gray {
  private static let long = 640
  /// How much a pixel may differ and still count as the same: grain and the traces of compression stay under it.
  private static let slack: Float = 0.02

  let width: Int
  let height: Int
  private(set) var pixels: [Float]  // from the top left, 0 to 1

  init(_ picture: CGImage) {
    let scale = Double(Self.long) / Double(max(picture.width, picture.height))
    let (width, height) = (max(16, Int(Double(picture.width) * scale)), max(16, Int(Double(picture.height) * scale)))
    var bytes = [UInt8](repeating: 0, count: width * height)
    bytes.withUnsafeMutableBytes { memory in
      let context = Self.context(memory.baseAddress, width, height)
      context?.interpolationQuality = .high
      context?.draw(picture, in: CGRect(x: 0, y: 0, width: width, height: height))
    }
    (self.width, self.height) = (width, height)
    pixels = bytes.map { Float($0) / 255 }
  }

  private static func context(_ memory: UnsafeMutableRawPointer?, _ width: Int, _ height: Int) -> CGContext? {
    CGContext(
      data: memory, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width,
      space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0)
  }

  var image: CGImage {
    var bytes = pixels.map { UInt8(max(0, min(255, $0 * 255))) }
    return bytes.withUnsafeMutableBytes { Self.context($0.baseAddress, width, height)!.makeImage()! }
  }

  /// The value where a move takes this place, or nil when that is outside the picture.
  private func value(_ column: Int, _ row: Int, _ move: matrix_float3x3) -> Float? {
    let to = move * SIMD3(Float(column), Float(height - 1 - row), 1)
    let (x, y) = (to.x / to.z, Float(height - 1) - to.y / to.z)
    guard x >= 0, y >= 0, x < Float(width - 1), y < Float(height - 1) else { return nil }
    let (left, top) = (Int(x), Int(y))
    let (across, down) = (x - Float(left), y - Float(top))
    let at = top * width + left
    return (pixels[at] * (1 - across) + pixels[at + 1] * across) * (1 - down)
      + (pixels[at + width] * (1 - across) + pixels[at + width + 1] * across) * down
  }

  func moved(by move: matrix_float3x3) -> Gray {
    var result = self
    for row in 0..<height {
      for column in 0..<width {
        result.pixels[row * width + column] = value(column, row, move) ?? 0
      }
    }
    return result
  }

  /// The share of this picture that is not found in the other one where the move says it went. One pixel to any side
  /// is still found, because no lining up is exact, and so is the same picture in another brightness, as in a fade.
  func share(notIn other: Gray, at move: matrix_float3x3) -> Double {
    var there = [Float](repeating: .nan, count: pixels.count)
    var (count, mine, theirs, theirsSquared, both) = (Float(0), Float(0), Float(0), Float(0), Float(0))
    for row in 0..<height {
      for column in 0..<width {
        guard let value = other.value(column, row, move) else { continue }
        let at = row * width + column
        there[at] = value
        count += 1
        mine += pixels[at]
        theirs += value
        theirsSquared += value * value
        both += pixels[at] * value
      }
    }
    guard count > Float(pixels.count) / 4 else { return 1 }
    let spread = theirsSquared / count - (theirs / count) * (theirs / count)
    let slope = spread > 0.0001 ? (both / count - (mine / count) * (theirs / count)) / spread : 1
    let gain = max(0.25, min(4, slope))
    let lift = (mine - gain * theirs) / count

    let around = [-width - 1, -width, -width + 1, -1, 0, 1, width - 1, width, width + 1]
    var gone = [Bool](repeating: false, count: pixels.count)
    var looked = 0
    for row in 1..<height - 1 {
      for column in 1..<width - 1 {
        let at = row * width + column
        var (least, most) = (Float.infinity, -Float.infinity)
        for step in around {
          // A place outside the other picture is not a number, and neither is then the least or the most.
          let value = there[at + step]
          if value.isNaN {
            least = .nan
            break
          }
          least = min(least, value)
          most = max(most, value)
        }
        if least.isNaN { continue }
        looked += 1
        let slack = Self.slack * max(1, gain)
        gone[at] = pixels[at] < gain * least + lift - slack || pixels[at] > gain * most + lift + slack
      }
    }
    guard looked > 0 else { return 1 }
    // A pixel almost alone is grain and not a thing that moved.
    var moved = 0
    for row in 1..<height - 1 {
      for column in 1..<width - 1 {
        let at = row * width + column
        if gone[at], around.count(where: { gone[at + $0] }) >= 4 { moved += 1 }
      }
    }
    return Double(moved) / Double(looked)
  }

  /// How far a move takes the middle of each quarter of the picture, on average, in picture widths.
  func distance(of move: matrix_float3x3) -> Double {
    let quarters: [SIMD2<Float>] = [SIMD2(0.25, 0.25), SIMD2(0.75, 0.25), SIMD2(0.25, 0.75), SIMD2(0.75, 0.75)]
    let far = quarters.map { quarter in
      let from = quarter * SIMD2(Float(width), Float(height))
      let to = move * SIMD3(from.x, from.y, 1)
      return simd_distance(SIMD2(to.x, to.y) / to.z, from)
    }
    return Double(far.reduce(0, +) / 4 / Float(width))
  }
}
