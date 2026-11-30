import Foundation
import ImageIO
import Vision

// Verify what a reader sees in the raster independently of the compositor
// and its text equivalent. This helper never sends the image off the Mini.
let data = FileHandle.standardInput.readDataToEndOfFile()
guard data.count <= 8 * 1024 * 1024,
      let source = CGImageSourceCreateWithData(data as CFData, nil),
      let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else { exit(1) }
let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.usesLanguageCorrection = false
request.recognitionLanguages = ["fr-FR", "en-US"]
try VNImageRequestHandler(cgImage: image).perform([request])
for result in request.results ?? [] {
    if let text = result.topCandidates(1).first { print(text.string) }
}
