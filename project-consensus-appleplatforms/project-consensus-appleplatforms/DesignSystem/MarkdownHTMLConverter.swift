import Foundation
import Markdown
import SwiftSoup

// MARK: - Bidirectional Composer Markdown <-> HTML Conversion

/// Converts Markdown / plain composer text to clean HTML using Apple's `swift-markdown` (`cmark-gfm`).
func composerTextToHTML(_ raw: String) -> String {
    let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    if trimmed.isEmpty { return "" }
    return HTMLFormatter.format(trimmed).trimmingCharacters(in: .whitespacesAndNewlines)
}

/// Converts stored HTML back into clean editable Markdown using `SwiftSoup` DOM traversal,
/// with centralized CommonMark escaping so literal characters round-trip losslessly.
func htmlToEditableMarkdown(_ html: String) -> String {
    MarkdownHTMLConverter.htmlToEditableMarkdown(html)
}

// MARK: - Converter & Centralized CommonMark Escaper

nonisolated private enum MarkdownEscaper {
    private static let inlineCharacters: [(String, String)] = [
        ("\\", "\\\\"),
        ("*", "\\*"),
        ("_", "\\_"),
        ("~", "\\~"),
        ("`", "\\`"),
        ("[", "\\["),
        ("]", "\\]")
    ]

    /// Escapes inline CommonMark punctuation inside literal text nodes.
    static func escapeInline(_ text: String) -> String {
        inlineCharacters.reduce(text) { partial, pair in
            partial.replacingOccurrences(of: pair.0, with: pair.1)
        }
    }

    /// Escapes leading block-level Markdown markers (`#`, `>`, `- `, `+ `, `1. `) on every line of a plain paragraph.
    static func escapeParagraphLines(_ text: String) -> String {
        text
            .components(separatedBy: "\n")
            .map(escapeLeadingBlockSyntax)
            .joined(separator: "\n")
    }

    private static func escapeLeadingBlockSyntax(_ line: String) -> String {
        if line.hasPrefix("#") || line.hasPrefix(">") || line.hasPrefix("- ") || line.hasPrefix("+ ") {
            return "\\" + line
        }
        // Escape ordered-list marker like "1. " at the start of a plain paragraph.
        if let dotRange = line.range(of: ". ") {
            let prefix = line[..<dotRange.lowerBound]
            if !prefix.isEmpty && prefix.allSatisfy(\.isNumber) {
                return "\(prefix)\\. \(line[dotRange.upperBound...])"
            }
        }
        return line
    }
}

private enum MarkdownHTMLConverter {
    static func htmlToEditableMarkdown(_ html: String) -> String {
        guard let body = try? SwiftSoup.parseBodyFragment(html).body() else {
            return html
        }
        var blocks: [String] = []
        for node in body.getChildNodes() {
            collectBlocks(node, into: &blocks)
        }
        return blocks
            .joined(separator: "\n\n")
            .replacingOccurrences(of: "\\n{3,}", with: "\n\n", options: .regularExpression)
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private static func collectBlocks(_ node: Node, into blocks: inout [String]) {
        if let textNode = node as? TextNode {
            let trimmed = textNode.text().trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty {
                blocks.append(MarkdownEscaper.escapeParagraphLines(MarkdownEscaper.escapeInline(trimmed)))
            }
            return
        }
        guard let el = node as? Element else { return }
        let tag = el.tagName().lowercased()

        switch tag {
        case "img":
            if let md = markdownImage(from: el) {
                blocks.append(md)
            }

        case "figure":
            for child in el.getChildNodes() {
                collectBlocks(child, into: &blocks)
            }

        case "ul", "ol":
            let ordered = (tag == "ol")
            let items = (try? el.select("> li").array()) ?? []
            let lines = items.enumerated().compactMap { index, li -> String? in
                let text = renderInline(li).trimmingCharacters(in: .whitespacesAndNewlines)
                guard !text.isEmpty else { return nil }
                return ordered ? "\(index + 1). \(text)" : "- \(text)"
            }
            if !lines.isEmpty {
                blocks.append(lines.joined(separator: "\n"))
            }

        case "blockquote":
            let text = renderInline(el).trimmingCharacters(in: .whitespacesAndNewlines)
            if !text.isEmpty {
                let quoted = text.components(separatedBy: "\n").map { "> \($0)" }.joined(separator: "\n")
                blocks.append(quoted)
            }

        case "pre":
            let code = ((try? el.text()) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if !code.isEmpty {
                blocks.append("```\n\(code)\n```")
            }

        case "h1", "h2", "h3", "h4", "h5", "h6":
            let level = Int(String(tag.dropFirst())) ?? 2
            let text = renderInline(el).trimmingCharacters(in: .whitespacesAndNewlines)
            if !text.isEmpty {
                blocks.append("\(String(repeating: "#", count: level)) \(text)")
            }

        default:
            let text = renderInline(el).trimmingCharacters(in: .whitespacesAndNewlines)
            if !text.isEmpty {
                blocks.append(MarkdownEscaper.escapeParagraphLines(text))
            }
        }
    }

    private static func renderInline(_ element: Element) -> String {
        var out = ""
        for node in element.getChildNodes() {
            if let textNode = node as? TextNode {
                out += MarkdownEscaper.escapeInline(textNode.getWholeText())
            } else if let child = node as? Element {
                let tag = child.tagName().lowercased()
                switch tag {
                case "br": out += "\n"
                case "strong", "b": out += "**\(renderInline(child))**"
                case "em", "i": out += "*\(renderInline(child))*"
                case "s", "del", "strike": out += "~~\(renderInline(child))~~"
                case "code": out += "`\((try? child.text()) ?? "")`"
                case "a":
                    let href = (try? child.attr("href")) ?? ""
                    let label = renderInline(child)
                    out += href.hasPrefix("http") ? "[\(label)](\(href))" : label
                case "img":
                    if let md = markdownImage(from: child) {
                        out += "\n\(md)\n"
                    }
                default:
                    out += renderInline(child)
                }
            }
        }
        return out
    }

    private static func markdownImage(from element: Element) -> String? {
        guard let src = try? element.attr("src"), src.hasPrefix("http") else { return nil }
        let alt = (try? element.attr("alt")) ?? ""
        return "![\(alt.isEmpty ? "image" : alt)](\(src))"
    }
}
