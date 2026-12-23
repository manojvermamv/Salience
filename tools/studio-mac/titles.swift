// Letters captions, headlines and credits, each as one see-through picture to lay over a video.
import CoreText
import Foundation
import ImageIO
import UniformTypeIdentifiers

struct Titles: StudioTool {
  struct Order: Decodable {
    struct Card: Decodable {
      enum Role: String, Decodable { case caption, headline, credit }
      let text: String
      let role: Role
    }
    let cards: [Card]
    let width: Int
    let height: Int
  }
  struct Settings: Codable { let look: String }

  static let look = "white with a soft dark outline"

  func card() async -> ToolCard {
    ToolCard(tool_id: "mac-titles", version: "1", name: "The Mac's own lettering", ability: "titles")
  }

  func obstacle() async -> Refusal? { nil }

  func plan(_ order: Order) async throws -> Option<Settings> {
    for card in order.cards { _ = try Lettering(card, order) }
    return Option(settings: Settings(look: Self.look), differs: [])
  }

  func make(_ order: Order, _ settings: Settings, in folder: URL, as name: String) async throws -> Made<NoAnswer> {
    var files: [MadeFile] = []
    for (number, card) in order.cards.enumerated() {
      let file = folder.appending(path: "\(name)-\(String(format: "%03d", number + 1)).png")
      try save(try Lettering(card, order).drawn(), to: file)
      files.append(MadeFile(path: file.path, media_type: "image/png"))
    }
    return Made(files: files)
  }
}

/// The part of the picture that no phone app covers with its own buttons and text, from the bottom left.
func safeArea(width: Double, height: Double) -> CGRect {
  let isTall = height / width > 1.6
  let (top, bottom, side) = isTall ? (0.14, 0.35, 0.06) : (0.05, 0.05, 0.05)
  return CGRect(
    x: width * side, y: height * bottom, width: width * (1 - 2 * side), height: height * (1 - top - bottom))
}

/// One text, laid out as large as its role wants and its place allows.
struct Lettering {
  /// How each role looks, as shares of the picture's shorter side, and of the safe area's height.
  private struct Style {
    let size: Double
    let tallest: Double
    let font: String
    let place: Double  // 0 at the bottom of the safe area, 1 at its top
  }

  private static let smallest = 7.0  // pixels; under this nobody can read it

  private let width: Int
  private let height: Int
  private let safe: CGRect
  private let style: Style
  private let text: String
  private let size: Double
  private let lines: [CTLine]

  init(_ card: Titles.Order.Card, _ order: Titles.Order) throws {
    (width, height) = (order.width, order.height)
    safe = safeArea(width: Double(width), height: Double(height))
    // Avenir Next comes with every Mac. The system's own font is meant for the screens of apps.
    style =
      switch card.role {
      case .caption: Style(size: 0.056, tallest: 0.45, font: "AvenirNext-Heavy", place: 0)
      case .headline: Style(size: 0.085, tallest: 0.75, font: "AvenirNext-Heavy", place: 0.6)
      // At the top, so that it can stand while captions are shown.
      case .credit: Style(size: 0.03, tallest: 0.6, font: "AvenirNext-DemiBold", place: 1)
      }
    text = card.text.components(separatedBy: .newlines)
      .map { $0.split(whereSeparator: \.isWhitespace).joined(separator: " ") }.filter { !$0.isEmpty }
      .joined(separator: "\n")
    let unseen: Set<Unicode.GeneralCategory> = [
      .control, .format, .spaceSeparator, .lineSeparator, .paragraphSeparator, .nonspacingMark, .enclosingMark,
    ]
    guard text.unicodeScalars.contains(where: { !unseen.contains($0.properties.generalCategory) }) else {
      throw Refusal("One of the cards has no text on it.")
    }

    var size = style.size * Double(min(width, height))
    while size >= Self.smallest {
      if let lines = Self.layout(text, style.font, size, Self.room(in: safe, size, style.tallest)) {
        (self.size, self.lines) = (size, lines)
        return
      }
      size *= 0.95
    }
    throw Refusal("A text of \(card.text.count) characters does not fit in a picture this small.")
  }

  /// The outline and its softness need room around the letters.
  private static func edge(_ size: Double) -> Double { size * 0.25 }

  private static func room(in safe: CGRect, _ size: Double, _ tallest: Double) -> CGSize {
    CGSize(width: safe.width - 2 * edge(size), height: safe.height * tallest - 2 * edge(size))
  }

  /// The lines of a text at one size, or nil when they need more room. The breaks that were asked for are kept when
  /// each line fits; else the text is broken into as few lines as it needs, of about the same length.
  private static func layout(_ text: String, _ font: String, _ size: Double, _ room: CGSize) -> [CTLine]? {
    let asked = text.split(separator: "\n").map { CTLineCreateWithAttributedString(lettered(String($0), font, size)) }
    func fits(_ lines: [CTLine]) -> Bool {
      lines.allSatisfy { extent($0).width <= room.width } && Spacing(lines, size).tall(lines.count) <= room.height
    }
    if fits(asked) { return asked }

    let whole = text.replacing("\n", with: " ")
    // Rather smaller letters than a broken word, except for a web address or the like.
    let words = whole.split(separator: " ").filter { word in
      word.count <= 30 && !word.unicodeScalars.contains(where: isWrittenWithoutSpaces)
    }
    if words.contains(where: {
      extent(CTLineCreateWithAttributedString(lettered(String($0), font, size))).width > room.width
    }) {
      return nil
    }
    let typesetter = CTTypesetterCreateWithAttributedString(lettered(whole, font, size))
    let fewest = broken(typesetter, whole, room.width)
    guard fits(fewest) else { return nil }
    var (narrow, wide) = (room.width / 4, room.width)
    while wide - narrow > size / 8 {
      let middle = (narrow + wide) / 2
      let lines = broken(typesetter, whole, middle)
      if lines.count == fewest.count, lines.allSatisfy({ extent($0).width <= middle }) {
        wide = middle
      } else {
        narrow = middle
      }
    }
    return broken(typesetter, whole, wide)
  }

  private static func broken(_ typesetter: CTTypesetter, _ text: String, _ width: Double) -> [CTLine] {
    var lines: [CTLine] = []
    var start = 0
    let end = text.utf16.count
    while start < end {
      let count = max(1, CTTypesetterSuggestLineBreak(typesetter, start, width))
      lines.append(CTTypesetterCreateLine(typesetter, CFRange(location: start, length: count)))
      start += count
    }
    return lines
  }

  private static func lettered(_ text: String, _ font: String, _ size: Double) -> CFAttributedString {
    let attributes: [CFString: Any] = [
      kCTFontAttributeName: CTFontCreateWithName(font as CFString, size, nil),
      // The letters take the colour that is set while drawing, so the same lines give the outline and the letters.
      kCTForegroundColorFromContextAttributeName: true,
    ]
    return CFAttributedStringCreate(nil, text as CFString, attributes as CFDictionary)
  }

  /// How far a line reaches, by its advance or by what is drawn, whichever is more.
  private static func extent(_ line: CTLine) -> CGRect {
    let drawn = CTLineGetBoundsWithOptions(line, .useGlyphPathBounds)
    let set = CTLineGetTypographicBounds(line, nil, nil, nil) - CTLineGetTrailingWhitespaceWidth(line)
    let space = CGRect(x: 0, y: 0, width: set, height: 0)
    return drawn.isNull || drawn.isInfinite ? space : drawn.union(space)
  }

  /// How far apart the lines of a text stand. Marks piled up on a letter get the room that they take.
  private struct Spacing {
    let below: Double  // from the lowest thing drawn to its line
    let line: Double

    init(_ lines: [CTLine], _ size: Double) {
      let extents = lines.map(extent)
      let above = extents.reduce(size * 0.9) { max($0, $1.maxY) }
      below = extents.reduce(size * 0.25) { max($0, -$1.minY) }
      line = max(size * 1.2, above + below)
    }

    func tall(_ count: Int) -> Double { Double(count) * line }
  }

  /// The picture as a PNG.
  func drawn() throws -> Data {
    let broken = Refusal("The lettering could not be drawn.", again: .later)
    guard let space = CGColorSpace(name: CGColorSpace.sRGB),
      let context = CGContext(
        data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0, space: space,
        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
    else { throw broken }
    let spacing = Spacing(lines, size)
    let left = safe.height - 2 * Self.edge(size) - spacing.tall(lines.count)
    let bottom = safe.minY + Self.edge(size) + style.place * left + spacing.below

    func letter(_ mode: CGTextDrawingMode) {
      context.setTextDrawingMode(mode)
      for (index, line) in lines.enumerated() {
        context.textPosition = CGPoint(
          x: safe.midX - Self.extent(line).midX, y: bottom + Double(lines.count - 1 - index) * spacing.line)
        CTLineDraw(line, context)
      }
    }
    context.setLineJoin(.round)
    context.setLineWidth(size * 0.13)
    context.setShadow(offset: .zero, blur: size * 0.12, color: CGColor(gray: 0, alpha: 0.75))
    context.setStrokeColor(CGColor(gray: 0.05, alpha: 0.9))
    context.setFillColor(CGColor(gray: 0.05, alpha: 0.9))
    context.beginTransparencyLayer(auxiliaryInfo: nil)
    letter(.fillStroke)
    context.endTransparencyLayer()
    context.setShadow(offset: .zero, blur: 0, color: nil)
    context.setFillColor(CGColor(gray: 1, alpha: 1))
    letter(.fill)

    let file = NSMutableData()
    guard let picture = context.makeImage(),
      let png = CGImageDestinationCreateWithData(file, UTType.png.identifier as CFString, 1, nil)
    else { throw broken }
    CGImageDestinationAddImage(png, picture, nil)
    guard CGImageDestinationFinalize(png) else { throw broken }
    return file as Data
  }
}
