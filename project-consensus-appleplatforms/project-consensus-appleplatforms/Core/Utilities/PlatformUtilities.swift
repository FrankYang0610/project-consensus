import Foundation
#if canImport(UIKit)
import UIKit
#elseif canImport(AppKit)
import AppKit
#endif

func formattedDepartmentName(_ name: String) -> String {
    var text = name.replacingOccurrences(of: "_", with: " ").localizedCapitalized
    text = text.replacingOccurrences(of: "\\bDepartment\\b", with: "Dept.", options: .regularExpression)
    text = text.replacingOccurrences(of: "\\bOf\\b", with: "of", options: .regularExpression)
    text = text.replacingOccurrences(of: "\\bAnd\\b", with: "and", options: .regularExpression)
    return text
}

enum ClipboardHelper {
    static func copy(_ text: String) {
        #if canImport(UIKit)
        UIPasteboard.general.string = text
        #elseif canImport(AppKit)
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        #endif
    }
}
