import Foundation
import SwiftUI
import SwiftSoup

// MARK: - Plain Text Helper (powered by SwiftSoup DOM parser)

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

// MARK: - Composer Markdown <-> HTML Conversion

func composerTextToHTML(_ raw: String) -> String {
    let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    if trimmed.isEmpty { return "" }
    if trimmed.contains("<p>") || trimmed.contains("<img ") || trimmed.contains("<ul>") || trimmed.contains("<ol>") {
        return trimmed
    }

    let lines = trimmed.components(separatedBy: .newlines)
    var htmlBlocks: [String] = []
    var currentListItems: [String] = []

    func flushList() {
        if !currentListItems.isEmpty {
            let items = currentListItems.map { "<li>\($0)</li>" }.joined()
            htmlBlocks.append("<ul>\(items)</ul>")
            currentListItems.removeAll()
        }
    }

    for line in lines {
        let stripped = line.trimmingCharacters(in: .whitespaces)
        if stripped.isEmpty {
            flushList()
            continue
        }
        if stripped.hasPrefix("- ") || stripped.hasPrefix("* ") {
            currentListItems.append(formatInlineMarkdownToHTML(String(stripped.dropFirst(2))))
        } else if stripped.hasPrefix("> ") {
            flushList()
            htmlBlocks.append("<blockquote><p>\(formatInlineMarkdownToHTML(String(stripped.dropFirst(2))))</p></blockquote>")
        } else if stripped.hasPrefix("### ") {
            flushList()
            htmlBlocks.append("<h3>\(formatInlineMarkdownToHTML(String(stripped.dropFirst(4))))</h3>")
        } else if stripped.hasPrefix("## ") {
            flushList()
            htmlBlocks.append("<h2>\(formatInlineMarkdownToHTML(String(stripped.dropFirst(3))))</h2>")
        } else if stripped.hasPrefix("# ") {
            flushList()
            htmlBlocks.append("<h1>\(formatInlineMarkdownToHTML(String(stripped.dropFirst(2))))</h1>")
        } else {
            flushList()
            htmlBlocks.append("<p>\(formatInlineMarkdownToHTML(stripped))</p>")
        }
    }
    flushList()
    return htmlBlocks.joined()
}

private let markdownEscapeTokens: [(escaped: String, token: String, literalHTML: String)] = [
    ("\\\\", "\u{E000}", "\\"),
    ("\\*", "\u{E001}", "*"),
    ("\\`", "\u{E002}", "`"),
    ("\\[", "\u{E003}", "["),
    ("\\]", "\u{E004}", "]"),
    ("\\!", "\u{E005}", "!"),
    ("\\#", "\u{E006}", "#"),
    ("\\>", "\u{E007}", "&gt;"),
    ("\\-", "\u{E008}", "-")
]

private func escapeMarkdownText(_ text: String, escapeLineStart: Bool = false) -> String {
    var out = text
        .replacingOccurrences(of: "\\", with: "\\\\")
        .replacingOccurrences(of: "*", with: "\\*")
        .replacingOccurrences(of: "`", with: "\\`")
        .replacingOccurrences(of: "[", with: "\\[")
        .replacingOccurrences(of: "]", with: "\\]")
    if escapeLineStart {
        if out.hasPrefix("#") {
            out = "\\" + out
        } else if out.hasPrefix(">") {
            out = "\\" + out
        } else if out.hasPrefix("- ") {
            out = "\\" + out
        }
    }
    return out
}

private func formatInlineMarkdownToHTML(_ text: String) -> String {
    var protected = text
    for entry in markdownEscapeTokens {
        protected = protected.replacingOccurrences(of: entry.escaped, with: entry.token)
    }

    var result = Entities.escape(protected)
    if let imgRegex = try? NSRegularExpression(pattern: "!\\[([^\\]]*)\\]\\((https?://[^\\s)]+)\\)") {
        result = imgRegex.stringByReplacingMatches(in: result, range: NSRange(result.startIndex..., in: result), withTemplate: "<img src=\"$2\" alt=\"$1\">")
    }
    if let linkRegex = try? NSRegularExpression(pattern: "\\[([^\\]]+)\\]\\((https?://[^\\s)]+)\\)") {
        result = linkRegex.stringByReplacingMatches(in: result, range: NSRange(result.startIndex..., in: result), withTemplate: "<a href=\"$2\">$1</a>")
    }
    if let boldRegex = try? NSRegularExpression(pattern: "\\*\\*(.+?)\\*\\*") {
        result = boldRegex.stringByReplacingMatches(in: result, range: NSRange(result.startIndex..., in: result), withTemplate: "<strong>$1</strong>")
    }
    if let italicRegex = try? NSRegularExpression(pattern: "(?<!\\*)\\*(?!\\*)(.+?)(?<!\\*)\\*(?!\\*)") {
        result = italicRegex.stringByReplacingMatches(in: result, range: NSRange(result.startIndex..., in: result), withTemplate: "<em>$1</em>")
    }
    if let codeRegex = try? NSRegularExpression(pattern: "`([^`]+)`") {
        result = codeRegex.stringByReplacingMatches(in: result, range: NSRange(result.startIndex..., in: result), withTemplate: "<code>$1</code>")
    }

    for entry in markdownEscapeTokens {
        result = result.replacingOccurrences(of: entry.token, with: entry.literalHTML)
    }
    return result
}

/// Converts stored HTML back into clean editable Markdown using SwiftSoup DOM traversal.
func htmlToEditableMarkdown(_ html: String) -> String {
    guard let body = try? SwiftSoup.parseBodyFragment(html).body() else {
        return html
    }
    var lines: [String] = []
    for node in body.getChildNodes() {
        collectEditableMarkdown(node, into: &lines)
    }
    return lines
        .joined(separator: "\n\n")
        .replacingOccurrences(of: "\\n{3,}", with: "\n\n", options: .regularExpression)
        .trimmingCharacters(in: .whitespacesAndNewlines)
}

private func collectEditableMarkdown(_ node: Node, into lines: inout [String]) {
    if let textNode = node as? TextNode {
        let t = textNode.text().trimmingCharacters(in: .whitespacesAndNewlines)
        if !t.isEmpty { lines.append(escapeMarkdownText(t, escapeLineStart: true)) }
        return
    }
    guard let el = node as? Element else { return }
    let tag = el.tagName().lowercased()
    switch tag {
    case "img":
        if let src = try? el.attr("src"), src.hasPrefix("http") {
            let alt = (try? el.attr("alt")) ?? "image"
            lines.append("![\(alt.isEmpty ? "image" : alt)](\(src))")
        }
    case "figure":
        for child in el.getChildNodes() {
            collectEditableMarkdown(child, into: &lines)
        }
    case "ul", "ol":
        let items = (try? el.select("> li").array()) ?? []
        let rendered = items.compactMap { li -> String? in
            let text = renderInlineMarkdown(li).trimmingCharacters(in: .whitespacesAndNewlines)
            return text.isEmpty ? nil : "- \(text)"
        }
        if !rendered.isEmpty { lines.append(rendered.joined(separator: "\n")) }
    case "blockquote":
        let text = renderInlineMarkdown(el).trimmingCharacters(in: .whitespacesAndNewlines)
        if !text.isEmpty { lines.append("> \(text)") }
    case "h1", "h2", "h3":
        let level = Int(String(tag.dropFirst())) ?? 2
        let text = renderInlineMarkdown(el).trimmingCharacters(in: .whitespacesAndNewlines)
        if !text.isEmpty { lines.append("\(String(repeating: "#", count: level)) \(text)") }
    default:
        let text = renderInlineMarkdown(el).trimmingCharacters(in: .whitespacesAndNewlines)
        if !text.isEmpty {
            let safe = (text.hasPrefix("#") || text.hasPrefix(">") || text.hasPrefix("- ")) ? "\\\(text)" : text
            lines.append(safe)
        }
    }
}

private func renderInlineMarkdown(_ element: Element) -> String {
    var out = ""
    for node in element.getChildNodes() {
        if let textNode = node as? TextNode {
            out += escapeMarkdownText(textNode.getWholeText())
        } else if let child = node as? Element {
            let tag = child.tagName().lowercased()
            switch tag {
            case "br": out += "\n"
            case "strong", "b": out += "**\(renderInlineMarkdown(child))**"
            case "em", "i": out += "*\(renderInlineMarkdown(child))*"
            case "code": out += "`\(renderInlineMarkdown(child))`"
            case "a":
                let href = (try? child.attr("href")) ?? ""
                let label = renderInlineMarkdown(child)
                out += href.hasPrefix("http") ? "[\(label)](\(href))" : label
            case "img":
                if let src = try? child.attr("src"), src.hasPrefix("http") {
                    let alt = (try? child.attr("alt")) ?? "image"
                    out += "\n![\(alt.isEmpty ? "image" : alt)](\(src))\n"
                }
            default:
                out += renderInlineMarkdown(child)
            }
        }
    }
    return out
}

// MARK: - Structured HTML Block Parser (SwiftSoup DOM -> SwiftUI RichBlock)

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
                // Paragraphs may contain inline <img> tags (common with CKEditor)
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
