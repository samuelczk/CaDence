// Draws the app icon at one size:  make_icon <pixels> <out.png>
// (a rounded blue tile with five connected cells: the same mark as in the app's sidebar)
import Cocoa

let size = CGFloat(Int(CommandLine.arguments[1])!)
let out = CommandLine.arguments[2]
let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size), pixelsHigh: Int(size), bitsPerSample: 8,
                           samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                           bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
let g = NSGraphicsContext.current!.cgContext
// Apple's icon grid: the tile fills 824 of 1024, with a soft shadow under it.
let u = size / 1024
let tile = CGRect(x: 100 * u, y: 100 * u, width: 824 * u, height: 824 * u)
let shape = CGPath(roundedRect: tile, cornerWidth: 186 * u, cornerHeight: 186 * u, transform: nil)
g.saveGState()
g.setShadow(offset: CGSize(width: 0, height: -10 * u), blur: 24 * u, color: CGColor(gray: 0, alpha: 0.30))
g.addPath(shape); g.setFillColor(CGColor(red: 0.18, green: 0.42, blue: 0.86, alpha: 1)); g.fillPath()
g.restoreGState()
g.saveGState(); g.addPath(shape); g.clip()
let colors = [CGColor(red: 0.36, green: 0.60, blue: 0.98, alpha: 1), CGColor(red: 0.13, green: 0.33, blue: 0.78, alpha: 1)] as CFArray
let grad = CGGradient(colorsSpace: CGColorSpaceCreateDeviceRGB(), colors: colors, locations: [0, 1])!
g.drawLinearGradient(grad, start: CGPoint(x: tile.minX, y: tile.maxY), end: CGPoint(x: tile.maxX, y: tile.minY), options: [])
g.restoreGState()
// The cells, on the sidebar mark's 32-unit grid (y runs downward there).
func p(_ x: CGFloat, _ y: CGFloat) -> CGPoint {
    CGPoint(x: tile.minX + x / 32 * tile.width, y: tile.maxY - y / 32 * tile.height)
}
let centre = p(16, 16)
let others: [(CGPoint, CGFloat)] = [(p(8.5, 10.5), 2.7), (p(23.5, 9.5), 2.7), (p(11.5, 24), 2.7), (p(24, 21.5), 2.7)]
g.setStrokeColor(CGColor(gray: 1, alpha: 0.95)); g.setLineWidth(1.7 / 32 * tile.width); g.setLineCap(.round)
for (pt, _) in others { g.move(to: centre); g.addLine(to: pt) }
g.strokePath()
g.setFillColor(CGColor(gray: 1, alpha: 1))
for (pt, r) in others + [(centre, 3.5)] {
    let rr = r / 32 * tile.width
    g.fillEllipse(in: CGRect(x: pt.x - rr, y: pt.y - rr, width: rr * 2, height: rr * 2))
}
NSGraphicsContext.current = nil
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: out))
