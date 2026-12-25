// Draws a graphic for a shot: what is said, with who says it, and a number large when there is one. It moves gently, and
// says itself that it is a graphic, so nobody takes it for footage.
import AVFoundation
import CoreGraphics
import CoreText
import Foundation

struct Graphic: StudioTool {
  struct Order: Decodable {
    struct Words: Decodable {
      let text: String
      let source: String
      let figure: String
    }
    let seconds: Double
    let aspect: String
    let words: Words?
  }
  struct Settings: Codable { let graphic: Bool }

  func card() async -> ToolCard {
    ToolCard(tool_id: "mac-graphic", version: "1", name: "A graphic", ability: "shot", origin: "graphic")
  }

  func obstacle() async -> Refusal? { nil }

  func plan(_ order: Order) async throws -> Option<Settings> {
    guard let words = order.words, !oneLine(words.text).isEmpty else {
      throw Refusal("Nothing is said over this shot that a graphic could show.")
    }
    return Option(settings: Settings(graphic: true), differs: [])
  }

  func make(_ order: Order, _ settings: Settings, in folder: URL, as name: String) async throws -> Made<NoAnswer> {
    guard let words = order.words else { throw Refusal("The order has no words for a graphic.") }
    let sizes = ["9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080), "4:5": (1080, 1350)]
    let (width, height) = sizes[order.aspect] ?? (1080, 1920)
    let file = folder.appending(path: "\(name).mp4")
    try? FileManager.default.removeItem(at: file)
    let sheet = Sheet(words, width: width, height: height, seed: fingerprint(words.text))
    try await film(sheet, seconds: order.seconds, to: file)
    return Made(files: [MadeFile(path: file.path, media_type: "video/mp4")])
  }
}

/// Everything on the graphic, laid out once and then drawn for each moment.
private struct Sheet {
  let size: CGSize
  let figure: (text: CTFrame, box: CGRect)?
  let lines: [(line: CTLine, at: CGPoint)]
  let source: (text: CTFrame, box: CGRect)?
  let label: CTLine
  let safe: CGRect
  let hue: Double
  let rule: CGRect

  init(_ words: Graphic.Order.Words, width: Int, height: Int, seed: String) {
    size = CGSize(width: width, height: height)
    safe = safeArea(width: Double(width), height: Double(height))
    let unit = Double(min(width, height))
    // Blue to teal, a little different for each text.
    hue = 0.52 + Double(seed.unicodeScalars.reduce(0) { ($0 &* 31 &+ Int($1.value)) % 1000 }) / 1000 * 0.12
    // The captions stand in the lowest fifth of the safe area.
    var place = CGRect(
      x: safe.minX + unit * 0.02, y: safe.minY + safe.height * 0.24, width: safe.width - unit * 0.04,
      height: safe.height * 0.66)
    let text = oneLine(words.text)
    label = CTLineCreateWithAttributedString(styled("GRAPHIC", unit * 0.026, bold: true, alpha: 0.75, spaced: true))
    var top = place.maxY
    if words.figure.isEmpty {
      figure = nil
    } else {
      let box = CGRect(x: place.minX, y: top - place.height * 0.34, width: place.width, height: place.height * 0.34)
      figure = (fitted(words.figure, in: box, largest: unit * 0.2, bold: true), box)
      top = box.minY - unit * 0.02
    }
    if words.source.isEmpty {
      source = nil
    } else {
      let box = CGRect(x: place.minX, y: place.minY, width: place.width, height: unit * 0.09)
      source = (fitted(oneLine(words.source), in: box, largest: unit * 0.036, bold: false, alpha: 0.85), box)
      place.origin.y += box.height + unit * 0.03
    }
    rule = CGRect(x: place.minX, y: place.minY - unit * 0.012, width: unit * 0.14, height: unit * 0.007)
    let box = CGRect(x: place.minX, y: place.minY + unit * 0.02, width: place.width, height: top - place.minY - unit * 0.02)
    let frame = fitted(text, in: box, largest: unit * (words.figure.isEmpty ? 0.075 : 0.054), bold: words.figure.isEmpty)
    let found = CTFrameGetLines(frame) as! [CTLine]
    var origins = [CGPoint](repeating: .zero, count: found.count)
    CTFrameGetLineOrigins(frame, CFRange(), &origins)
    lines = zip(found, origins).map { ($0, CGPoint(x: box.minX + $1.x, y: box.minY + $1.y)) }
  }

  func draw(in context: CGContext, at moment: Double, of seconds: Double) {
    let space = CGColorSpace(name: CGColorSpace.sRGB)!
    let deep = colour(hue, 0.62, 0.20)
    let light = colour(hue - 0.05, 0.55, 0.38)
    let sky = CGGradient(colorsSpace: space, colors: [deep, light] as CFArray, locations: [0, 1])!
    context.drawLinearGradient(
      sky, start: .zero, end: CGPoint(x: size.width * 0.4, y: size.height),
      options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
    // Two large, soft lights drift slowly, so that it is never still.
    let share = moment / max(seconds, 0.1)
    for (number, start) in [(0.15, 0.8), (0.9, 0.25)].enumerated() {
      let way = number == 0 ? share : -share
      let centre = CGPoint(x: size.width * (start.0 + 0.22 * way), y: size.height * (start.1 + 0.08 * way))
      let glow = CGGradient(
        colorsSpace: space, colors: [colour(hue - 0.1, 0.5, 0.75, 0.35), colour(hue, 0.5, 0.5, 0)] as CFArray,
        locations: [0, 1])!
      context.drawRadialGradient(
        glow, startCenter: centre, startRadius: 0, endCenter: centre, endRadius: size.width * 0.75, options: [])
    }
    context.textPosition = CGPoint(x: safe.minX + size.width * 0.02, y: safe.maxY - min(size.width, size.height) * 0.035)
    CTLineDraw(label, context)
    if let figure {
      appear(in: context, at: moment - 0.05) { context in
        let grown = 0.92 + 0.08 * eased(moment / 0.7)
        context.translateBy(x: figure.box.minX, y: figure.box.midY)
        context.scaleBy(x: grown, y: grown)
        context.translateBy(x: -figure.box.minX, y: -figure.box.midY)
        CTFrameDraw(figure.text, context)
      }
    }
    for (number, one) in lines.enumerated() {
      appear(in: context, at: moment - 0.15 - 0.12 * Double(number)) { context in
        context.textPosition = one.at
        CTLineDraw(one.line, context)
      }
    }
    let after = moment - 0.3 - 0.12 * Double(lines.count)
    if let source {
      appear(in: context, at: after) { CTFrameDraw(source.text, $0) }
      context.setFillColor(CGColor(gray: 1, alpha: 0.9))
      context.fill(CGRect(origin: rule.origin, size: CGSize(width: rule.width * eased(after / 0.6), height: rule.height)))
    }
  }

  /// Comes up from a little below, and is then as clear as the rest.
  private func appear(in context: CGContext, at moment: Double, _ draw: (CGContext) -> Void) {
    let share = eased(moment / 0.45)
    guard share > 0 else { return }
    context.saveGState()
    context.setAlpha(share)
    context.translateBy(x: 0, y: -(1 - share) * size.height * 0.018)
    draw(context)
    context.restoreGState()
  }
}

private func eased(_ share: Double) -> Double {
  let share = min(max(share, 0), 1)
  return 1 - pow(1 - share, 3)
}

private func colour(_ hue: Double, _ saturation: Double, _ brightness: Double, _ alpha: Double = 1) -> CGColor {
  let part = hue * 6
  func channel(_ shift: Double) -> Double {
    let at = (shift + part).truncatingRemainder(dividingBy: 6)
    return brightness * (1 - saturation * max(0, min(at, 4 - at, 1)))
  }
  return CGColor(srgbRed: channel(5), green: channel(3), blue: channel(1), alpha: alpha)
}

private func styled(
  _ text: String, _ size: Double, bold: Bool, alpha: Double = 1, spaced: Bool = false
) -> NSAttributedString {
  let font = CTFontCreateUIFontForLanguage(bold ? .emphasizedSystem : .system, size, nil)!
  var spacing = size * 0.14
  let paragraph = withUnsafeBytes(of: &spacing) { bytes in
    var setting = CTParagraphStyleSetting(
      spec: .lineSpacingAdjustment, valueSize: MemoryLayout<CGFloat>.size, value: bytes.baseAddress!)
    return CTParagraphStyleCreate(&setting, 1)
  }
  return NSAttributedString(
    string: text,
    attributes: [
      NSAttributedString.Key(kCTFontAttributeName as String): font,
      NSAttributedString.Key(kCTForegroundColorAttributeName as String): CGColor(gray: 1, alpha: alpha),
      NSAttributedString.Key(kCTParagraphStyleAttributeName as String): paragraph,
      NSAttributedString.Key(kCTKernAttributeName as String): spaced ? size * 0.18 : 0,
    ])
}

/// The text as large as it fits into a box, from its top.
private func fitted(_ text: String, in box: CGRect, largest: Double, bold: Bool, alpha: Double = 1) -> CTFrame {
  var size = largest
  while true {
    let setter = CTFramesetterCreateWithAttributedString(styled(text, size, bold: bold, alpha: alpha))
    let frame = CTFramesetterCreateFrame(setter, CFRange(), CGPath(rect: box, transform: nil), nil)
    if CTFrameGetVisibleStringRange(frame).length >= text.utf16.count || size < 12 { return frame }
    size *= 0.94
  }
}

private func film(_ sheet: Sheet, seconds: Double, to file: URL) async throws {
  let (width, height, fps) = (Int(sheet.size.width), Int(sheet.size.height), 30)
  let writer = try AVAssetWriter(outputURL: file, fileType: .mp4)
  let input = AVAssetWriterInput(
    mediaType: .video,
    outputSettings: [
      AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: width, AVVideoHeightKey: height,
      AVVideoCompressionPropertiesKey: [AVVideoAverageBitRateKey: 10_000_000],
      AVVideoColorPropertiesKey: [
        AVVideoColorPrimariesKey: AVVideoColorPrimaries_ITU_R_709_2,
        AVVideoTransferFunctionKey: AVVideoTransferFunction_ITU_R_709_2,
        AVVideoYCbCrMatrixKey: AVVideoYCbCrMatrix_ITU_R_709_2,
      ],
    ])
  let frames = AVAssetWriterInputPixelBufferAdaptor(
    assetWriterInput: input,
    sourcePixelBufferAttributes: [
      kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
      kCVPixelBufferWidthKey as String: width, kCVPixelBufferHeightKey as String: height,
    ])
  writer.add(input)
  let failed = Refusal("The graphic could not be written as a video.", again: .later)
  guard writer.startWriting() else { throw failed }
  writer.startSession(atSourceTime: .zero)
  let count = Int((seconds * Double(fps)).rounded(.up))
  for number in 0..<count {
    while !input.isReadyForMoreMediaData { try await Task.sleep(for: .milliseconds(2)) }
    guard let pool = frames.pixelBufferPool else { throw failed }
    var made: CVPixelBuffer?
    guard CVPixelBufferPoolCreatePixelBuffer(nil, pool, &made) == kCVReturnSuccess, let buffer = made else { throw failed }
    CVPixelBufferLockBaseAddress(buffer, [])
    if let context = CGContext(
      data: CVPixelBufferGetBaseAddress(buffer), width: width, height: height, bitsPerComponent: 8,
      bytesPerRow: CVPixelBufferGetBytesPerRow(buffer), space: CGColorSpace(name: CGColorSpace.sRGB)!,
      bitmapInfo: CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)
    {
      sheet.draw(in: context, at: Double(number) / Double(fps), of: seconds)
    }
    CVPixelBufferUnlockBaseAddress(buffer, [])
    guard frames.append(buffer, withPresentationTime: CMTime(value: CMTimeValue(number), timescale: CMTimeScale(fps)))
    else { throw failed }
  }
  input.markAsFinished()
  await writer.finishWriting()
  guard writer.status == .completed else { throw failed }
}
