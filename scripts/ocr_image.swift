import Foundation
import Vision
import CoreGraphics
import ImageIO

guard CommandLine.arguments.count == 2 else {
    FileHandle.standardError.write(Data("usage: ocr_image.swift <image-path>\n".utf8))
    exit(64)
}

let imageURL = URL(fileURLWithPath: CommandLine.arguments[1])
guard let source = CGImageSourceCreateWithURL(imageURL as CFURL, nil),
      let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
    FileHandle.standardError.write(Data("failed to load image\n".utf8))
    exit(65)
}

let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.usesLanguageCorrection = true
request.recognitionLanguages = ["zh-Hans", "zh-Hant", "en-US"]

let handler = VNImageRequestHandler(cgImage: image, options: [:])

do {
    try handler.perform([request])
} catch {
    FileHandle.standardError.write(Data("ocr failed: \(error.localizedDescription)\n".utf8))
    exit(66)
}

let lines = (request.results ?? []).compactMap { observation in
    observation.topCandidates(1).first?.string
}

print(lines.joined(separator: "\n"))
