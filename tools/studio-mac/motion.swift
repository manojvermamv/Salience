// How much moves in a clip by itself, apart from the camera.
import AVFoundation
import Accelerate
import Foundation
import Vision
import simd

struct Motion: Codable {
  /// The share of the picture, 0 to 1, that still moved after the camera's own move was taken out. A first line, not a
  /// proof: a panned or zoomed photo stays under 0.005, but not one with snow, a sliding logo or strong grain on it,
  /// and a real thing that is small or slow can stay under it too.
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
      var move = compared(first, second)
      // A dissolve, a flicker of light or a light leak changes the picture without moving anything. Halfway it is just
      // the mix of what was before and what comes after. A thing that moves is not, as far as sharp edges can show.
      if move.by_itself > 0.002, let between = await frame(at: start + Self.apart / 2),
        between.changed(from: .mix(first, second)) < first.changed(from: second) / 20
      {
        move = Motion(by_itself: 0, camera: move.camera)
      }
      moves.append(move)
    }
    guard moves.count * 2 >= count else { throw Refusal("Too many of the clip's frames could not be read.") }
    func middle(_ values: [Double]) -> Double { (values.sorted()[(values.count - 1) / 2] * 10_000).rounded() / 10_000 }
    return Motion(by_itself: middle(moves.map(\.by_itself)), camera: middle(moves.map(\.camera)))
  }

  /// So many pictures from all over the clip, large enough to read what is written in them.
  func pictures(_ count: Int) async -> [CGImage] {
    let large = AVAssetImageGenerator(asset: frames.asset)
    large.appliesPreferredTrackTransform = true
    large.maximumSize = CGSize(width: 1280, height: 1280)
    // Else it gives the nearest key frame, and the same one several times over.
    large.requestedTimeToleranceBefore = .zero
    large.requestedTimeToleranceAfter = .zero
    var found: [CGImage] = []
    for number in 0..<count {
      let time = CMTime(seconds: seconds * (Double(number) + 0.5) / Double(count), preferredTimescale: 6000)
      if let image = try? await large.image(at: time).image { found.append(image) }
    }
    return found
  }

  private func frame(at time: Double) async -> Gray? {
    (try? await frames.image(at: CMTime(seconds: time, preferredTimescale: 6000)).image).map(Gray.init)
  }

  /// Line the second frame up with the first in several ways and keep the one that leaves least. Vision finds a small
  /// turn or zoom well but loses its way when the picture jumps, so the shift is taken out first.
  private func compared(_ first: Gray, _ second: Gray) -> Motion {
    var tried = [first.over(second, at: matrix_identity_float3x3)]
    for start in [shift(from: first, to: second), matrix_identity_float3x3] {
      var move = start
      for step in 0..<4 {
        if step > 0 {
          guard let rest = turn(from: first, to: second.moved(by: move)) else { break }
          move = move * rest
        }
        tried.append(first.over(second, at: move))
      }
      if let last = tried.last, last.rest < 0.004 { break }
    }
    // What differs all over the picture, even where it lies best, is grain. Taken from the best place alone, so that a
    // wrong one, where everything differs, cannot excuse itself.
    let grain = tried.map(\.rest).min() ?? 0
    let best = tried.map { (left: first.share(notIn: $0, grain: grain), move: $0.move) }.min { $0.left < $1.left }!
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
  /// How much a pixel may always differ and still count as the same, for the traces of compression.
  private static let slack: Float = 0.02

  let width: Int
  let height: Int
  private(set) var sharp: [Float]  // from the top left, 0 to 1
  private(set) var pixels: [Float]  // the same, smoothed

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
    sharp = bytes.map { Float($0) / 255 }
    pixels = Self.smoothed(bytes, width, height).map { Float($0) / 255 }
  }

  /// Each pixel as the mean of the 5 by 5 around it, so that film grain does not count as things that move.
  private static func smoothed(_ bytes: [UInt8], _ width: Int, _ height: Int) -> [UInt8] {
    var given = bytes
    var made = bytes
    given.withUnsafeMutableBytes { given in
      made.withUnsafeMutableBytes { made in
        let (high, wide) = (vImagePixelCount(height), vImagePixelCount(width))
        var from = vImage_Buffer(data: given.baseAddress, height: high, width: wide, rowBytes: width)
        var to = vImage_Buffer(data: made.baseAddress, height: high, width: wide, rowBytes: width)
        vImageBoxConvolve_Planar8(&from, &to, nil, 0, 0, 5, 5, 0, vImage_Flags(kvImageEdgeExtend))
      }
    }
    return made
  }

  static func mix(_ one: Gray, _ other: Gray) -> Gray {
    var result = one
    result.sharp = zip(one.sharp, other.sharp).map { ($0 + $1) / 2 }
    return result
  }

  /// The share of the picture that is not the same in the other one, pixel by pixel.
  func changed(from other: Gray) -> Double {
    let (gain, lift) = Self.light(sharp, as: other.sharp)
    let count = zip(sharp, other.sharp).count { abs($0 - gain * $1 - lift) > 0.03 }
    return Double(count) / Double(sharp.count)
  }

  /// The share of pixels in one part, given in shares of the picture, that are not the same in the other one.
  func changed(from other: Gray, in part: CGRect, but hole: CGRect) -> Double {
    let part = part.intersection(CGRect(x: 0, y: 0, width: 1, height: 1))
    if part.isEmpty || width != other.width || height != other.height { return 1 }
    var (looked, changed) = (0, 0)
    for row in Int((1 - part.maxY) * Double(height))..<Int((1 - part.minY) * Double(height)) {
      for column in Int(part.minX * Double(width))..<Int(part.maxX * Double(width)) {
        let place = CGPoint(x: Double(column) / Double(width), y: 1 - Double(row) / Double(height))
        if hole.contains(place) { continue }
        looked += 1
        let at = row * width + column
        if abs(pixels[at] - other.pixels[at]) > 0.06 { changed += 1 }
      }
    }
    return looked == 0 ? 0 : Double(changed) / Double(looked)
  }

  /// What turns the brightness of one picture into that of the other, as in a fade. Places without a value are skipped.
  private static func light(_ mine: [Float], as theirs: [Float]) -> (gain: Float, lift: Float) {
    var (count, one, other, squared, both) = (Float(0), Float(0), Float(0), Float(0), Float(0))
    for (mine, theirs) in zip(mine, theirs) where !theirs.isNaN {
      count += 1
      one += mine
      other += theirs
      squared += theirs * theirs
      both += mine * theirs
    }
    guard count > 0 else { return (1, 0) }
    let spread = squared / count - (other / count) * (other / count)
    let slope = spread > 0.0001 ? (both / count - (one / count) * (other / count)) / spread : 1
    let gain = max(0.25, min(4, slope))
    return (gain, (one - gain * other) / count)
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

  /// Another picture, moved so that it lies over this one and with the same brightness, as after a fade.
  struct Over {
    let move: matrix_float3x3
    let pixels: [Float]  // not a number outside the other picture
    let rest: Float  // how much the pixel in the middle of all differs
  }

  func over(_ other: Gray, at move: matrix_float3x3) -> Over {
    var there = [Float](repeating: .nan, count: pixels.count)
    var count = 0
    for row in 0..<height {
      for column in 0..<width {
        guard let value = other.value(column, row, move) else { continue }
        let at = row * width + column
        there[at] = value
        count += 1
      }
    }
    guard count > pixels.count / 4 else { return Over(move: move, pixels: [], rest: .infinity) }
    let (gain, lift) = Self.light(pixels, as: there)
    for at in there.indices { there[at] = gain * there[at] + lift }
    // One in some hundred pixels is enough to know the middle one.
    let rests = stride(from: 0, to: there.count, by: 97).map { abs(pixels[$0] - there[$0]) }.filter { !$0.isNaN }
    return Over(move: move, pixels: there, rest: rests.sorted()[rests.count / 2])
  }

  /// The share of this picture that is not found in the one that lies over it. One pixel to any side is still found,
  /// because no lining up is exact.
  func share(notIn over: Over, grain: Float) -> Double {
    let there = over.pixels
    if there.isEmpty { return 1 }
    // Water or leaves that move all over the picture look like grain too, so there is an end to what it explains.
    let slack = min(0.06, max(Self.slack, 4.5 * grain))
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
        gone[at] = pixels[at] < least - slack || pixels[at] > most + slack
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
