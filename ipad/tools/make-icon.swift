import CoreGraphics
import ImageIO
import UniformTypeIdentifiers
import Foundation
// usage: swift make-icon.swift out.png
let n = 1024
let cs = CGColorSpace(name: CGColorSpace.sRGB)!
let ctx = CGContext(data: nil, width: n, height: n, bitsPerComponent: 8, bytesPerRow: 0, space: cs,
                    bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!
let g = CGGradient(colorsSpace: cs, colors: [CGColor(red: 0.49, green: 0.42, blue: 0.95, alpha: 1),
                                             CGColor(red: 0.20, green: 0.15, blue: 0.55, alpha: 1)] as CFArray, locations: [0, 1])!
ctx.drawLinearGradient(g, start: CGPoint(x: 0, y: CGFloat(n)), end: CGPoint(x: CGFloat(n), y: 0), options: [])
ctx.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
let heights: [CGFloat] = [180, 340, 520, 380, 640, 400, 520, 300, 180]
let w: CGFloat = 52, gap: CGFloat = 40
let total = CGFloat(heights.count) * w + CGFloat(heights.count - 1) * gap
var x = (CGFloat(n) - total) / 2
for h in heights {
    let r = CGRect(x: x, y: (CGFloat(n) - h) / 2, width: w, height: h)
    ctx.addPath(CGPath(roundedRect: r, cornerWidth: w / 2, cornerHeight: w / 2, transform: nil)); ctx.fillPath()
    x += w + gap
}
let d = CGImageDestinationCreateWithURL(URL(fileURLWithPath: CommandLine.arguments[1]) as CFURL, UTType.png.identifier as CFString, 1, nil)!
CGImageDestinationAddImage(d, ctx.makeImage()!, nil); CGImageDestinationFinalize(d)
