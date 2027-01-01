import Foundation
import CoreSpotlight
import UniformTypeIdentifiers

final class SpotlightIndexer {
    static let shared = SpotlightIndexer()
    static let domainID = "io.github.ai-passport-tv.RooTV.library"

    private static let itemIDPrefix = "rootv:lib:"
    private static let searchIDPrefix = "rootv:search:"
    private static let maxIndexedItems = 200
    private static let maxIDLength = 256
    private static let maxTitleLength = 300
    private static let maxDescriptionLength = 500
    private static let maxKeywordCount = 20
    private static let maxKeywordLength = 64
    private static let maxSearchQueryLength = 200

    private let stateQueue = DispatchQueue(label: "io.github.ai-passport-tv.RooTV.spotlight", qos: .utility)
    private var isBusy = false
    private var pendingReplacement: [CSSearchableItem]?

    private init() {}

    func indexLibraryItems(_ items: [[String: Any]]) {
        guard CSSearchableIndex.isIndexingAvailable() else { return }
        let searchableItems = Self.buildSearchableItems(from: items)
        enqueueReplacement(searchableItems)
    }

    func clearAll() {
        guard CSSearchableIndex.isIndexingAvailable() else { return }
        enqueueReplacement([])
    }

    static func routeForIdentifier(_ rawIdentifier: String) -> String {
        let trimmed = rawIdentifier.trimmingCharacters(in: .whitespacesAndNewlines)
        let allowed = CharacterSet.urlQueryAllowed.subtracting(CharacterSet(charactersIn: "&=+#"))
        if trimmed.hasPrefix(itemIDPrefix) {
            let rawID = String(trimmed.dropFirst(itemIDPrefix.count))
                .trimmingCharacters(in: .whitespacesAndNewlines)
            let decoded = rawID.removingPercentEncoding ?? rawID
            let itemID = decoded.trimmingCharacters(in: .whitespacesAndNewlines)
            let hasControl = itemID.unicodeScalars.contains { CharacterSet.controlCharacters.contains($0) }
            guard !itemID.isEmpty, itemID.count <= maxIDLength, !hasControl,
                  let encoded = itemID.addingPercentEncoding(withAllowedCharacters: allowed) else {
                return "#/lib/local"
            }
            return "#/lib/local?open=\(encoded)"
        }
        guard trimmed.hasPrefix(searchIDPrefix) else {
            return "#/lib/local"
        }
        let rawQuery = String(trimmed.dropFirst(searchIDPrefix.count))
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let decoded = rawQuery.removingPercentEncoding ?? rawQuery
        let query = decoded.trimmingCharacters(in: .whitespacesAndNewlines)
        let hasControl = query.unicodeScalars.contains { CharacterSet.controlCharacters.contains($0) }
        guard !query.isEmpty, query.count <= maxSearchQueryLength, !hasControl,
              let encoded = query.addingPercentEncoding(withAllowedCharacters: allowed) else {
            return "#/lib/local"
        }
        return "#/action/search?q=\(encoded)"
    }

    private func enqueueReplacement(_ items: [CSSearchableItem]) {
        stateQueue.async { [weak self] in
            guard let self = self else { return }
            if self.isBusy {
                self.pendingReplacement = items
                return
            }
            self.isBusy = true
            self.performReplacement(items)
        }
    }

    private func performReplacement(_ items: [CSSearchableItem]) {
        let index = CSSearchableIndex.default()
        index.deleteSearchableItems(withDomainIdentifiers: [Self.domainID]) { [weak self] _ in
            guard let self = self else { return }
            if items.isEmpty {
                self.finishCurrentBatch()
                return
            }
            index.indexSearchableItems(items) { [weak self] _ in
                self?.finishCurrentBatch()
            }
        }
    }

    private func finishCurrentBatch() {
        stateQueue.async { [weak self] in
            guard let self = self else { return }
            if let next = self.pendingReplacement {
                self.pendingReplacement = nil
                self.performReplacement(next)
            } else {
                self.isBusy = false
            }
        }
    }

    private static func buildSearchableItems(from items: [[String: Any]]) -> [CSSearchableItem] {
        var result: [CSSearchableItem] = []
        var seenIDs = Set<String>()
        result.reserveCapacity(min(items.count, maxIndexedItems))

        for item in items {
            if result.count >= maxIndexedItems {
                break
            }
            // Defense in depth: strictly exclude vaulted or hidden items from Spotlight.
            if isFlaggedTrue(item["vault"]) || isFlaggedTrue(item["hidden"]) {
                continue
            }

            guard let rawID = cleanString(item["id"], maxLength: maxIDLength),
                  let title = cleanString(item["title"], maxLength: maxTitleLength) else {
                continue
            }

            let uniqueID: String
            if rawID.hasPrefix(itemIDPrefix) || rawID.hasPrefix(searchIDPrefix) {
                uniqueID = rawID
            } else {
                uniqueID = itemIDPrefix + rawID
            }
            guard seenIDs.insert(uniqueID).inserted else {
                continue
            }

            let contentType = resolveContentType(item)
            let attributeSet = CSSearchableItemAttributeSet(contentType: contentType)
            attributeSet.title = title

            if let desc = cleanString(item["description"], maxLength: maxDescriptionLength)
                ?? cleanString(item["subtitle"], maxLength: maxDescriptionLength) {
                attributeSet.contentDescription = desc
            }

            if let rawKeywords = item["keywords"] as? [String] {
                var keywords: [String] = []
                for kw in rawKeywords {
                    if keywords.count >= maxKeywordCount { break }
                    if let cleaned = cleanString(kw, maxLength: maxKeywordLength) {
                        keywords.append(cleaned)
                    }
                }
                if !keywords.isEmpty {
                    attributeSet.keywords = keywords
                }
            }

            let searchable = CSSearchableItem(
                uniqueIdentifier: uniqueID,
                domainIdentifier: domainID,
                attributeSet: attributeSet
            )
            result.append(searchable)
        }
        return result
    }

    private static func resolveContentType(_ item: [String: Any]) -> UTType {
        let kind = ((item["kind"] as? String) ?? (item["type"] as? String) ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
        switch kind {
        case "", "movie", "tv", "series", "episode", "video", "anime", "show":
            return .movie
        default:
            return .content
        }
    }

    private static func isFlaggedTrue(_ raw: Any?) -> Bool {
        if let b = raw as? Bool { return b }
        if let n = raw as? NSNumber { return n.boolValue }
        if let s = raw as? String {
            let lower = s.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            return lower == "true" || lower == "1"
        }
        return false
    }

    private static func cleanString(_ raw: Any?, maxLength: Int) -> String? {
        guard let text = raw as? String else { return nil }
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed.count <= maxLength else { return nil }
        let hasControl = trimmed.unicodeScalars.contains { CharacterSet.controlCharacters.contains($0) }
        guard !hasControl else { return nil }
        return trimmed
    }
}
