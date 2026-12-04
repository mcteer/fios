import CoreGraphics
import CoreText
import Foundation
import CoreImage
import Vision
import ImageIO
import UniformTypeIdentifiers

enum RenderError: Error {
    case invalidInput, invalidArt, overflow, missingGlyph, encodingFailed
}

struct Handout: Decodable {
    let title: String
    let clue: String
    let artwork: Data
}

func render(_ handout: Handout) throws -> Data {
    let limit = 4 * 1024 * 1024
    guard !handout.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
          !handout.clue.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
          handout.title.utf8.count <= 320, handout.clue.utf8.count <= 16384,
          handout.artwork.count <= limit,
          let source = CGImageSourceCreateWithData(handout.artwork as CFData, nil),
          CGImageSourceGetType(source) == UTType.png.identifier as CFString,
          CGImageSourceGetCount(source) == 1,
          let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
          let width = properties[kCGImagePropertyPixelWidth] as? Int,
          let height = properties[kCGImagePropertyPixelHeight] as? Int,
          (1...1536).contains(width), (1...1536).contains(height),
          let art = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
        throw RenderError.invalidArt
    }

    let space = CGColorSpace(name: CGColorSpace.sRGB)!
    guard let canvas = CGContext(data: nil, width: 1600, height: 1200, bitsPerComponent: 8,
                                 bytesPerRow: 0, space: space,
                                 bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else {
        throw RenderError.encodingFailed
    }
    canvas.setFillColor(CGColor(red: 0.98, green: 0.96, blue: 0.92, alpha: 1))
    canvas.fill(CGRect(x: 0, y: 0, width: 1600, height: 1200))
    let pane = CGRect(x: 64, y: 64, width: 736, height: 1072)
    let scale = min(pane.width / CGFloat(width), pane.height / CGFloat(height))
    let fitted = CGSize(width: CGFloat(width) * scale, height: CGFloat(height) * scale)
    canvas.draw(art, in: CGRect(x: pane.midX - fitted.width / 2, y: pane.midY - fitted.height / 2,
                                width: fitted.width, height: fitted.height))

    let text = NSMutableAttributedString(string: "")
    for (value, name, size) in [(handout.title + "\n\n", "Georgia-Bold", 44.0),
                                (handout.clue, "Georgia", 32.0)] {
        let font = CTFontCreateWithName(name as CFString, size, nil)
        let attributes: [NSAttributedString.Key: Any] = [
            NSAttributedString.Key(kCTFontAttributeName as String): font,
            NSAttributedString.Key(kCTForegroundColorAttributeName as String):
                CGColor(red: 0.13, green: 0.10, blue: 0.08, alpha: 1),
        ]
        text.append(NSAttributedString(string: value, attributes: attributes))
    }
    let bounds = CGRect(x: 864, y: 64, width: 672, height: 1072)
    let frame = CTFramesetterCreateFrame(CTFramesetterCreateWithAttributedString(text),
                                        CFRange(location: 0, length: 0),
                                        CGPath(rect: bounds, transform: nil), nil)
    guard CTFrameGetVisibleStringRange(frame).length == text.length else { throw RenderError.overflow }
    // Core Text handles shaping and fallback. A zero glyph indicates that the
    // fallback chain still could not draw the character.
    for line in CTFrameGetLines(frame) as! [CTLine] {
        if CTLineGetTypographicBounds(line, nil, nil, nil) > bounds.width {
            throw RenderError.overflow
        }
        for run in CTLineGetGlyphRuns(line) as! [CTRun] {
            // Core Text's LastResort glyph is nonzero but displays a placeholder.
            // Treat that substitution like a missing glyph before releasing pixels.
            let attributes = CTRunGetAttributes(run) as NSDictionary
            if let font = attributes[kCTFontAttributeName] {
                let name = CTFontCopyPostScriptName(font as! CTFont) as String
                if name.lowercased().contains("lastresort") { throw RenderError.missingGlyph }
            }
            let count = CTRunGetGlyphCount(run)
            var glyphs = [CGGlyph](repeating: 0, count: count)
            CTRunGetGlyphs(run, CFRange(location: 0, length: count), &glyphs)
            guard !glyphs.contains(0) else { throw RenderError.missingGlyph }
        }
    }
    CTFrameDraw(frame, canvas)
    guard let raster = canvas.makeImage() else { throw RenderError.encodingFailed }
    return try canonicalPNG(raster)
}

func normalizeReference(_ data: Data, codingFormat: String? = nil) throws -> Data {
    let codingTypes = ["PNG": UTType.png.identifier, "JPEG": UTType.jpeg.identifier, "WEBP": "org.webmproject.webp"]
    let allowedTypes = codingFormat.map { [codingTypes[$0]].compactMap { $0 } }
        ?? [UTType.png.identifier, UTType.jpeg.identifier, UTType.heic.identifier]
    let limit = codingFormat == nil ? 8192 : 2048
    let pixels = codingFormat == nil ? 24_000_000 : 2048 * 2048
    guard let source = CGImageSourceCreateWithData(data as CFData, nil),
          let type = CGImageSourceGetType(source) as String?,
          allowedTypes.contains(type),
          CGImageSourceGetCount(source) == 1,
          let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
          let width = properties[kCGImagePropertyPixelWidth] as? Int,
          let height = properties[kCGImagePropertyPixelHeight] as? Int,
          (1...limit).contains(width), (1...limit).contains(height), width * height <= pixels else {
        throw RenderError.invalidArt
    }
    // Apply camera orientation and reduce the decode footprint before rasterizing.
    let options = [kCGImageSourceCreateThumbnailFromImageAlways: true,
                   kCGImageSourceCreateThumbnailWithTransform: true,
                   kCGImageSourceThumbnailMaxPixelSize: 1024] as [CFString: Any]
    guard let thumbnail = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary),
          let color = CGColorSpace(name: CGColorSpace.sRGB),
          let canvas = CGContext(data: nil, width: thumbnail.width, height: thumbnail.height,
                                  bitsPerComponent: 8, bytesPerRow: 0, space: color,
                                  bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else {
        throw RenderError.invalidArt
    }
    let bounds = CGRect(x: 0, y: 0, width: thumbnail.width, height: thumbnail.height)
    canvas.setFillColor(gray: 1, alpha: 1)
    canvas.fill(bounds)
    canvas.draw(thumbnail, in: bounds)
    guard let image = canvas.makeImage() else { throw RenderError.encodingFailed }
    return try canonicalPNG(image)
}

// Return an 8-bit coverage plane in the normalized portrait's pixel coordinates.
func personMask(_ data: Data) throws -> Data {
    guard let source = CGImageSourceCreateWithData(data as CFData, nil),
          CGImageSourceGetType(source) == UTType.png.identifier as CFString,
          CGImageSourceGetCount(source) == 1,
          let info = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
          let w = info[kCGImagePropertyPixelWidth] as? Int, (1...1024).contains(w),
          let h = info[kCGImagePropertyPixelHeight] as? Int, (1...1024).contains(h),
          let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else { throw RenderError.invalidArt }
    let request = VNGeneratePersonSegmentationRequest()
    request.qualityLevel = .accurate
    request.outputPixelFormat = kCVPixelFormatType_OneComponent8
    try VNImageRequestHandler(cgImage: image).perform([request])
    guard let observation = request.results?.first else { throw RenderError.invalidArt }
    let mask = CIImage(cvPixelBuffer: observation.pixelBuffer)
    let context = CIContext(options: [.cacheIntermediates: false])
    guard let gray = context.createCGImage(mask, from: mask.extent),
          let plane = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w,
                                space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue)
    else { throw RenderError.invalidArt }
    plane.interpolationQuality = .high
    plane.draw(gray, in: CGRect(x: 0, y: 0, width: w, height: h))
    guard let pixels = plane.data else { throw RenderError.invalidArt }
    return Data(bytes: pixels, count: w * h)
}

func canonicalPNG(_ raster: CGImage) throws -> Data {
    let encoded = NSMutableData()
    guard let writer = CGImageDestinationCreateWithData(encoded, UTType.png.identifier as CFString, 1, nil) else {
        throw RenderError.encodingFailed
    }
    CGImageDestinationAddImage(writer, raster, nil)
    guard CGImageDestinationFinalize(writer) else { throw RenderError.encodingFailed }

    // Drop all ancillary chunks. The raster is a single RGB frame and its
    // minimal representation never carries source color profiles or text.
    let png = encoded as Data
    var canonical = png.prefix(8)
    var offset = 8
    while offset + 12 <= png.count {
        let length = png[offset..<(offset + 4)].reduce(0) { ($0 << 8) | Int($1) }
        let end = offset + 12 + length
        guard end <= png.count else { throw RenderError.encodingFailed }
        let type = String(decoding: png[(offset + 4)..<(offset + 8)], as: UTF8.self)
        if ["IHDR", "IDAT", "IEND"].contains(type) { canonical.append(png[offset..<end]) }
        offset = end
        if type == "IEND", offset == png.count, canonical.count <= 8 * 1024 * 1024 {
            return canonical
        }
    }
    throw RenderError.encodingFailed
}

do {
    let args = Array(CommandLine.arguments.dropFirst())
    let coding = args.count == 2 && args[0] == "--normalize-coding-image"
    guard args.isEmpty || args == ["--normalize-reference"] || args == ["--person-mask"] || coding else {
        throw RenderError.invalidInput
    }
    let normalize = !args.isEmpty
    let maxInput = (coding ? 4 : normalize ? 12 : 6) * 1024 * 1024
    // Pipe reads can return fewer bytes than requested even before EOF.
    var request = Data()
    while let chunk = try FileHandle.standardInput.read(upToCount: 65536), !chunk.isEmpty {
        guard request.count + chunk.count <= maxInput else { throw RenderError.invalidInput }
        request.append(chunk)
    }
    let output: Data
    if args == ["--person-mask"] { output = try personMask(request) }
    else if normalize { output = try normalizeReference(request, codingFormat: coding ? args[1] : nil) }
    else { output = try render(JSONDecoder().decode(Handout.self, from: request)) }
    try FileHandle.standardOutput.write(contentsOf: output)
} catch {
    // Neither the document text nor the supplied image reaches diagnostics.
    let reason = (error as? RenderError).map { String(describing: $0) } ?? "invalidInput"
    FileHandle.standardError.write(Data((reason + "\n").utf8))
    exit(1)
}
