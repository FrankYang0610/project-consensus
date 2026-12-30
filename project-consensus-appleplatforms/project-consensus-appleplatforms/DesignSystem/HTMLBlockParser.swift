import Foundation
import SwiftUI
import SwiftSoup

// MARK: - Plain Text Summary (powered by SwiftSoup DOM)

func htmlToPlainText(_ html: String) -> String {
    guard !html.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return "" }
    do {
        let doc = try SwiftSoup.parseBodyFragment(html)
        for img in try doc.select("img") {
            try img.replaceWith(TextNode(" [Image] ", nil))
        }
        return try doc.text().trimmingCharacters(in: .whitespacesAndNewlines)
    } catch {
        return html.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

// MARK: - Structured HTML Block AST (SwiftSoup DOM -> SwiftUI RichBlock)

enum RichBlock: Identifiable {
    case text(id: Int, attributed: AttributedString, style: TextBlockStyle)
    case image(id: Int, url: URL, alt: String?)
    case divider(id: Int)

    enum TextBlockStyle {
        case body
        case heading(Int)
        case quote
        case code
        case listItem(prefix: String)
    }

    var id: Int {
        switch self {
        case .text(let id, _, _): return id
        case .image(let id, _, _): return id
        case .divider(let id): return id
        }
    }
}

enum HTMLBlockParser {
    static func parse(_ html: String) -> [RichBlock] {
        guard let body = try? SwiftSoup.parseBodyFragment(html).body() else {
            let trimmed = html.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? [] : [.text(id: 0, attributed: AttributedString(trimmed), style: .body)]
        }

        var blocks: [RichBlock] = []
        var nextID = 0
        walkBlockChildren(body.getChildNodes(), blocks: &blocks, nextID: &nextID)
        return blocks
    }

    private static func walkBlockChildren(_ nodes: [Node], blocks: inout [RichBlock], nextID: inout Int) {
        var inlineBuffer = AttributedString()

        func flushInlineBuffer() {
            let plain = String(inlineBuffer.characters).trimmingCharacters(in: .whitespacesAndNewlines)
            if !plain.isEmpty {
                blocks.append(.text(id: nextID, attributed: inlineBuffer, style: .body))
                nextID += 1
            }
            inlineBuffer = AttributedString()
        }

        for node in nodes {
            if let textNode = node as? TextNode {
                let text = textNode.text()
                if !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    inlineBuffer.append(AttributedString(text))
                }
                continue
            }
            guard let el = node as? Element else { continue }
            let tag = el.tagName().lowercased()

            switch tag {
            case "img":
                flushInlineBuffer()
                appendImage(from: el, blocks: &blocks, nextID: &nextID)

            case "hr":
                flushInlineBuffer()
                blocks.append(.divider(id: nextID))
                nextID += 1

            case "figure", "div", "section", "article":
                flushInlineBuffer()
                walkBlockChildren(el.getChildNodes(), blocks: &blocks, nextID: &nextID)

            case "h1", "h2", "h3", "h4", "h5", "h6":
                flushInlineBuffer()
                let level = Int(String(tag.dropFirst())) ?? 2
                let attr = buildAttributedString(from: el)
                if !String(attr.characters).trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    blocks.append(.text(id: nextID, attributed: attr, style: .heading(level)))
                    nextID += 1
                }

            case "blockquote":
                flushInlineBuffer()
                let attr = buildAttributedString(from: el)
                if !String(attr.characters).trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    blocks.append(.text(id: nextID, attributed: attr, style: .quote))
                    nextID += 1
                }

            case "pre":
                flushInlineBuffer()
                let codeText = ((try? el.text()) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                if !codeText.isEmpty {
                    blocks.append(.text(id: nextID, attributed: AttributedString(codeText), style: .code))
                    nextID += 1
                }

            case "ul", "ol":
                flushInlineBuffer()
                let ordered = (tag == "ol")
                let items = (try? el.select("> li").array()) ?? []
                for (idx, li) in items.enumerated() {
                    let prefix = ordered ? "\(idx + 1)." : "•"
                    let attr = buildAttributedString(from: li)
                    if !String(attr.characters).trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        blocks.append(.text(id: nextID, attributed: attr, style: .listItem(prefix: prefix)))
                        nextID += 1
                    }
                }

            case "p":
                flushInlineBuffer()
                if let imgs = try? el.select("img"), !imgs.isEmpty() {
                    walkInlineWithImages(el.getChildNodes(), blocks: &blocks, nextID: &nextID)
                } else {
                    let attr = buildAttributedString(from: el)
                    if !String(attr.characters).trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        blocks.append(.text(id: nextID, attributed: attr, style: .body))
                        nextID += 1
                    }
                }

            default:
                inlineBuffer.append(buildAttributedString(from: el))
            }
        }
        flushInlineBuffer()
    }

    private static func walkInlineWithImages(_ nodes: [Node], blocks: inout [RichBlock], nextID: inout Int) {
        var buffer = AttributedString()
        func flush() {
            if !String(buffer.characters).trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                blocks.append(.text(id: nextID, attributed: buffer, style: .body))
                nextID += 1
            }
            buffer = AttributedString()
        }

        for node in nodes {
            if let el = node as? Element, el.tagName().lowercased() == "img" {
                flush()
                appendImage(from: el, blocks: &blocks, nextID: &nextID)
            } else {
                appendInlineNode(node, into: &buffer, traits: .init())
            }
        }
        flush()
    }

    private static func appendImage(from el: Element, blocks: inout [RichBlock], nextID: inout Int) {
        guard let rawSrc = try? el.attr("src"),
              rawSrc.hasPrefix("http://") || rawSrc.hasPrefix("https://"),
              let url = URL(string: rawSrc) else { return }
        let alt = (try? el.attr("alt")).flatMap { $0.isEmpty ? nil : $0 }
        blocks.append(.image(id: nextID, url: url, alt: alt))
        nextID += 1
    }

    private struct InlineTraits {
        var bold = false
        var italic = false
        var code = false
        var strikethrough = false
        var underline = false
        var link: URL? = nil
    }

    private static func buildAttributedString(from element: Element) -> AttributedString {
        var out = AttributedString()
        for child in element.getChildNodes() {
            appendInlineNode(child, into: &out, traits: InlineTraits())
        }
        return out
    }

    private static func appendInlineNode(_ node: Node, into out: inout AttributedString, traits: InlineTraits) {
        if let textNode = node as? TextNode {
            let text = textNode.getWholeText()
            guard !text.isEmpty else { return }
            var piece = AttributedString(text)
            if traits.bold && traits.italic {
                piece.inlinePresentationIntent = [.stronglyEmphasized, .emphasized]
            } else if traits.bold {
                piece.inlinePresentationIntent = .stronglyEmphasized
            } else if traits.italic {
                piece.inlinePresentationIntent = .emphasized
            }
            if traits.code {
                piece.inlinePresentationIntent = .code
            }
            if traits.strikethrough {
                piece.strikethroughStyle = .single
            }
            if traits.underline {
                piece.underlineStyle = .single
            }
            if let link = traits.link {
                piece.link = link
            }
            out.append(piece)
            return
        }

        guard let el = node as? Element else { return }
        let tag = el.tagName().lowercased()
        if tag == "br" {
            out.append(AttributedString("\n"))
            return
        }
        var nextTraits = traits
        switch tag {
        case "strong", "b": nextTraits.bold = true
        case "em", "i": nextTraits.italic = true
        case "code": nextTraits.code = true
        case "s", "del", "strike": nextTraits.strikethrough = true
        case "u": nextTraits.underline = true
        case "a":
            if let href = try? el.attr("href"), href.hasPrefix("http"), let url = URL(string: href) {
                nextTraits.link = url
            }
        default: break
        }
        for child in el.getChildNodes() {
            appendInlineNode(child, into: &out, traits: nextTraits)
        }
    }
}
