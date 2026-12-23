import AppKit
import CoreGraphics
import Foundation

guard CommandLine.arguments.count >= 2 else {
    fputs("Usage: generate_icon.swift <output_png_path> [file_to_badge] [icns_path]\n", stderr)
    exit(1)
}

// Mode 2: apply an .icns file icon onto a .dmg or file in Finder
if CommandLine.arguments.count == 4 && CommandLine.arguments[1] == "--apply-icon" {
    let targetPath = CommandLine.arguments[2]
    let icnsPath = CommandLine.arguments[3]
    if let img = NSImage(contentsOfFile: icnsPath) {
        let ok = NSWorkspace.shared.setIcon(img, forFile: targetPath, options: [])
        if !ok {
            fputs("Warning: Failed to apply Finder icon to \(targetPath)\n", stderr)
        }
    }
    exit(0)
}

let outputPath = CommandLine.arguments[1]
let size: CGFloat = 1024
let rep = NSBitmapImageRep(
    bitmapDataPlanes: nil,
    pixelsWide: Int(size),
    pixelsHigh: Int(size),
    bitsPerSample: 8,
    samplesPerPixel: 4,
    hasAlpha: true,
    isPlanar: false,
    colorSpaceName: .deviceRGB,
    bytesPerRow: 0,
    bitsPerPixel: 0
)!

NSGraphicsContext.saveGraphicsState()
let ctx = NSGraphicsContext(bitmapImageRep: rep)!
NSGraphicsContext.current = ctx
let cg = ctx.cgContext

cg.clear(CGRect(x: 0, y: 0, width: size, height: size))

// 1. macOS squircle background with gradient
let inset: CGFloat = 72
let bgRect = CGRect(x: inset, y: inset, width: size - inset * 2, height: size - inset * 2)
let squircle = NSBezierPath(roundedRect: bgRect, xRadius: 196, yRadius: 196)

cg.saveGState()
cg.setShadow(offset: CGSize(width: 0, height: -14), blur: 32, color: NSColor.black.withAlphaComponent(0.28).cgColor)
NSColor(calibratedRed: 0.16, green: 0.34, blue: 0.90, alpha: 1.0).setFill()
squircle.fill()
cg.restoreGState()

cg.saveGState()
squircle.addClip()
let gradient = NSGradient(colors: [
    NSColor(calibratedRed: 0.18, green: 0.45, blue: 0.98, alpha: 1.0),
    NSColor(calibratedRed: 0.33, green: 0.27, blue: 0.90, alpha: 1.0),
    NSColor(calibratedRed: 0.46, green: 0.18, blue: 0.82, alpha: 1.0),
])!
gradient.draw(in: bgRect, angle: -55)

// Subtle top inner sheen
let sheen = NSBezierPath(roundedRect: bgRect.insetBy(dx: 4, dy: 4), xRadius: 192, yRadius: 192)
sheen.lineWidth = 6
NSColor.white.withAlphaComponent(0.22).setStroke()
sheen.stroke()
cg.restoreGState()

// 2. Folder silhouette (CoreGraphics y=0 is bottom-left)
let folderPath = NSBezierPath()
let fx: CGFloat = 236
let fy: CGFloat = 290
let fw: CGFloat = 552
let fh: CGFloat = 410
let r: CGFloat = 42

// Back tab + main body
let tab = NSBezierPath()
tab.move(to: CGPoint(x: fx, y: fy + fh - 110))
tab.line(to: CGPoint(x: fx, y: fy + fh - r))
tab.curve(to: CGPoint(x: fx + r, y: fy + fh), controlPoint1: CGPoint(x: fx, y: fy + fh), controlPoint2: CGPoint(x: fx, y: fy + fh))
tab.line(to: CGPoint(x: fx + 190, y: fy + fh))
tab.curve(to: CGPoint(x: fx + 235, y: fy + fh - 26), controlPoint1: CGPoint(x: fx + 215, y: fy + fh), controlPoint2: CGPoint(x: fx + 225, y: fy + fh - 14))
tab.line(to: CGPoint(x: fx + 258, y: fy + fh - 56))
tab.line(to: CGPoint(x: fx + fw - r, y: fy + fh - 56))
tab.curve(to: CGPoint(x: fx + fw, y: fy + fh - 56 - r), controlPoint1: CGPoint(x: fx + fw, y: fy + fh - 56), controlPoint2: CGPoint(x: fx + fw, y: fy + fh - 56))
tab.line(to: CGPoint(x: fx + fw, y: fy + fh - 120))
tab.close()

NSColor.white.withAlphaComponent(0.82).setFill()
tab.fill()

// Front card of folder
let frontRect = CGRect(x: fx, y: fy, width: fw, height: fh - 74)
let front = NSBezierPath(roundedRect: frontRect, xRadius: r, yRadius: r)
cg.saveGState()
cg.setShadow(offset: CGSize(width: 0, height: -8), blur: 18, color: NSColor.black.withAlphaComponent(0.18).cgColor)
NSColor.white.setFill()
front.fill()
cg.restoreGState()

// 3. SmartSort 4-point sparkle inside folder
func drawSparkle(center: CGPoint, radius: CGFloat, color: NSColor) {
    let p = NSBezierPath()
    let inner = radius * 0.28
    p.move(to: CGPoint(x: center.x, y: center.y + radius))
    p.curve(to: CGPoint(x: center.x + radius, y: center.y),
            controlPoint1: CGPoint(x: center.x + inner * 0.4, y: center.y + inner),
            controlPoint2: CGPoint(x: center.x + inner, y: center.y + inner * 0.4))
    p.curve(to: CGPoint(x: center.x, y: center.y - radius),
            controlPoint1: CGPoint(x: center.x + inner, y: center.y - inner * 0.4),
            controlPoint2: CGPoint(x: center.x + inner * 0.4, y: center.y - inner))
    p.curve(to: CGPoint(x: center.x - radius, y: center.y),
            controlPoint1: CGPoint(x: center.x - inner * 0.4, y: center.y - inner),
            controlPoint2: CGPoint(x: center.x - inner, y: center.y - inner * 0.4))
    p.curve(to: CGPoint(x: center.x, y: center.y + radius),
            controlPoint1: CGPoint(x: center.x - inner, y: center.y + inner * 0.4),
            controlPoint2: CGPoint(x: center.x - inner * 0.4, y: center.y + inner))
    p.close()
    color.setFill()
    p.fill()
}

let accent = NSColor(calibratedRed: 0.29, green: 0.30, blue: 0.90, alpha: 1.0)
let gold = NSColor(calibratedRed: 0.98, green: 0.72, blue: 0.16, alpha: 1.0)
drawSparkle(center: CGPoint(x: 495, y: 455), radius: 88, color: accent)
drawSparkle(center: CGPoint(x: 618, y: 530), radius: 38, color: gold)
drawSparkle(center: CGPoint(x: 392, y: 388), radius: 26, color: gold)

NSGraphicsContext.restoreGraphicsState()

let pngData = rep.representation(using: .png, properties: [:])!
try pngData.write(to: URL(fileURLWithPath: outputPath))
