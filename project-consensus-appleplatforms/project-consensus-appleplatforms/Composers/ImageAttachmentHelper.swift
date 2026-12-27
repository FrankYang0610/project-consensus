import Foundation
import SwiftUI
import PhotosUI
#if canImport(UIKit)
import UIKit
#elseif canImport(AppKit)
import AppKit
#endif

enum ImageUploadHelper {
    /// Normalizes picked photo data to JPEG (max ~4.5 MB, matching backend's 5 MB limit) and uploads to `/api/upload/image/`.
    static func uploadPickedItem(_ item: PhotosPickerItem, folder: String = "images") async throws -> String {
        guard let rawData = try await item.loadTransferable(type: Data.self) else {
            throw APIError.encodingFailed
        }
        let prepared = prepareImageData(rawData)
        let filename = "upload-\(UUID().uuidString.prefix(8)).\(prepared.ext)"
        return try await APIService.shared.uploadImage(
            data: prepared.data,
            filename: filename,
            mimeType: prepared.mimeType,
            folder: folder
        )
    }

    private static func prepareImageData(_ rawData: Data) -> (data: Data, ext: String, mimeType: String) {
        let maxBytes = 4_500_000
        #if canImport(UIKit)
        if let image = UIImage(data: rawData) {
            var quality: CGFloat = 0.85
            var jpeg = image.jpegData(compressionQuality: quality)
            while let data = jpeg, data.count > maxBytes, quality > 0.25 {
                quality -= 0.15
                jpeg = image.jpegData(compressionQuality: quality)
            }
            if let jpeg {
                return (jpeg, "jpg", "image/jpeg")
            }
        }
        #elseif canImport(AppKit)
        if let image = NSImage(data: rawData),
           let tiff = image.tiffRepresentation,
           let rep = NSBitmapImageRep(data: tiff) {
            var quality: Double = 0.85
            var jpeg = rep.representation(using: .jpeg, properties: [.compressionFactor: quality])
            while let data = jpeg, data.count > maxBytes, quality > 0.25 {
                quality -= 0.15
                jpeg = rep.representation(using: .jpeg, properties: [.compressionFactor: quality])
            }
            if let jpeg {
                return (jpeg, "jpg", "image/jpeg")
            }
        }
        #endif
        return (rawData, "jpg", "image/jpeg")
    }
}
