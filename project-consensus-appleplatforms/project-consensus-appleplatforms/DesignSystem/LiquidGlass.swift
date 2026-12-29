import SwiftUI

// MARK: - Authentic iOS 26 / macOS 26 Liquid Glass Modifiers

extension View {
    /// Applies Apple's Liquid Glass material in a rounded rectangle on iOS/macOS 26+, with visionOS fallback.
    @ViewBuilder
    func liquidGlassRect(
        cornerRadius: CGFloat = 20,
        tint: Color? = nil,
        interactive: Bool = false
    ) -> some View {
        #if os(visionOS)
        self
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
            .glassBackgroundEffect(in: RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
        #else
        if let tint {
            self.glassEffect(
                .regular.tint(tint).interactive(interactive),
                in: RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
            )
        } else {
            self.glassEffect(
                .regular.interactive(interactive),
                in: RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
            )
        }
        #endif
    }

    /// Applies Apple's Liquid Glass material in a capsule shape.
    @ViewBuilder
    func liquidGlassCapsule(
        tint: Color? = nil,
        interactive: Bool = false
    ) -> some View {
        #if os(visionOS)
        self
            .background(.regularMaterial, in: Capsule())
            .glassBackgroundEffect(in: Capsule())
        #else
        if let tint {
            self.glassEffect(.regular.tint(tint).interactive(interactive), in: .capsule)
        } else {
            self.glassEffect(.regular.interactive(interactive), in: .capsule)
        }
        #endif
    }

    /// Applies Apple's Liquid Glass material in a circle shape.
    @ViewBuilder
    func liquidGlassCircle(
        tint: Color? = nil,
        interactive: Bool = true
    ) -> some View {
        #if os(visionOS)
        self
            .background(.regularMaterial, in: Circle())
            .glassBackgroundEffect(in: Circle())
        #else
        if let tint {
            self.glassEffect(.regular.tint(tint).interactive(interactive), in: .circle)
        } else {
            self.glassEffect(.regular.interactive(interactive), in: .circle)
        }
        #endif
    }

    @ViewBuilder
    func liquidButtonStyle(prominent: Bool = false) -> some View {
        #if os(visionOS)
        if prominent {
            self.buttonStyle(.borderedProminent)
        } else {
            self.buttonStyle(.bordered)
        }
        #else
        if prominent {
            self.buttonStyle(.glassProminent)
        } else {
            self.buttonStyle(.glass)
        }
        #endif
    }

    /// Native system grouped canvas + soft scroll-edge refraction so Liquid Glass bars,
    /// toolbars, and tab bars lens cleanly over scrolling content (Apple WWDC25 HIG).
    func liquidCanvasBackground() -> some View {
        self
            .scrollEdgeEffectStyle(.soft, for: .all)
            .background(LiquidCanvasBackground().ignoresSafeArea())
    }

    /// Inner container background using WWDC25 `ConcentricRectangle` to match outer card curvature.
    func concentricRowSurface() -> some View {
        self.background(
            Color.primary.opacity(0.045),
            in: ConcentricRectangle(corners: .concentric(minimum: 12), isUniform: true)
        )
    }
}

// MARK: - Glass Effect Container Wrapper

struct LiquidGlassCluster<Content: View>: View {
    var spacing: CGFloat = 10
    @ViewBuilder let content: () -> Content

    var body: some View {
        #if os(visionOS)
        content()
        #else
        GlassEffectContainer(spacing: spacing) {
            content()
        }
        #endif
    }
}

// MARK: - Native Grouped Canvas Background

struct LiquidCanvasBackground: View {
    var body: some View {
        #if os(iOS)
        Color(.systemGroupedBackground)
        #else
        Color(nsColor: .windowBackgroundColor)
        #endif
    }
}

// MARK: - Concentric Content Card (Content Layer beneath Floating Liquid Glass)

struct LiquidCard<Content: View>: View {
    var cornerRadius: CGFloat = 24
    var padding: CGFloat = 16
    @ViewBuilder let content: () -> Content

    var body: some View {
        content()
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(padding)
            .background(surfaceColor, in: RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
            .containerShape(.rect(cornerRadius: cornerRadius))
    }

    private var surfaceColor: Color {
        #if os(iOS)
        Color(.secondarySystemGroupedBackground)
        #else
        Color(nsColor: .controlBackgroundColor)
        #endif
    }
}

struct LiquidSectionCard<Content: View, Trailing: View>: View {
    let title: String
    let systemImage: String
    @ViewBuilder let trailing: () -> Trailing
    @ViewBuilder let content: () -> Content

    init(
        title: String,
        systemImage: String,
        @ViewBuilder trailing: @escaping () -> Trailing,
        @ViewBuilder content: @escaping () -> Content
    ) {
        self.title = title
        self.systemImage = systemImage
        self.trailing = trailing
        self.content = content
    }

    init(
        title: String,
        systemImage: String,
        @ViewBuilder content: @escaping () -> Content
    ) where Trailing == EmptyView {
        self.title = title
        self.systemImage = systemImage
        self.trailing = { EmptyView() }
        self.content = content
    }

    var body: some View {
        LiquidCard {
            VStack(alignment: .leading, spacing: 14) {
                HStack(spacing: 8) {
                    Label(title, systemImage: systemImage)
                        .font(.headline)
                        .lineLimit(1)
                        .minimumScaleFactor(0.8)
                    Spacer(minLength: 4)
                    trailing()
                }
                content()
            }
        }
    }
}

// MARK: - Floating Liquid Glass Bottom Composer Bar (for `.safeAreaBar(edge: .bottom)`)

struct LiquidFloatingComposerBar: View {
    @Binding var text: String
    @Binding var isAnonymous: Bool
    let placeholder: String
    let replyingToName: String?
    let isSending: Bool
    let resetToken: Int
    let onClearReplyTarget: () -> Void
    let onSend: () -> Void

    @Environment(LocalizationManager.self) private var l10n
    @FocusState private var isInputFocused: Bool

    private var canSend: Bool {
        !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !isSending
    }

    var body: some View {
        VStack(spacing: 8) {
            if let targetName = replyingToName {
                HStack(spacing: 6) {
                    Image(systemName: "arrowshape.turn.up.left.fill")
                        .font(.caption2)
                        .foregroundStyle(.tint)
                    Text("\(l10n.t("reviews.replyingTo")) \(targetName)")
                        .font(.caption.weight(.medium))
                        .foregroundStyle(.primary)
                        .lineLimit(1)
                    Spacer()
                    Button(action: onClearReplyTarget) {
                        Image(systemName: "xmark.circle.fill")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                    }
                    .buttonStyle(.plain)
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 7)
                .liquidGlassCapsule()
            }

            LiquidGlassCluster(spacing: 8) {
                HStack(alignment: .bottom, spacing: 8) {
                    Button {
                        withAnimation(.snappy) { isAnonymous.toggle() }
                    } label: {
                        Image(systemName: isAnonymous ? "eye.slash.fill" : "eye.slash")
                            .font(.subheadline.weight(.medium))
                            .foregroundStyle(isAnonymous ? .white : .secondary)
                            .frame(width: 40, height: 40)
                            .liquidGlassCircle(tint: isAnonymous ? .accentColor : nil, interactive: true)
                    }
                    .buttonStyle(.plain)
                    .help(l10n.t("reviews.postAnonymously"))

                    TextField(placeholder, text: $text, axis: .vertical)
                        .id(resetToken)
                        .focused($isInputFocused)
                        .lineLimit(1...5)
                        .padding(.horizontal, 14)
                        .padding(.vertical, 10)
                        .frame(maxWidth: .infinity, minHeight: 40)
                        .liquidGlassRect(cornerRadius: 20)

                    Button {
                        dismissKeyboard()
                        onSend()
                    } label: {
                        Group {
                            if isSending {
                                ProgressView().controlSize(.small)
                            } else {
                                Image(systemName: "arrow.up")
                                    .font(.subheadline.weight(.bold))
                                    .foregroundStyle(.white)
                            }
                        }
                        .frame(width: 40, height: 40)
                        .liquidGlassCircle(
                            tint: canSend ? .accentColor : .secondary.opacity(0.4),
                            interactive: true
                        )
                    }
                    .buttonStyle(.plain)
                    .disabled(!canSend)
                }
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
        .onChange(of: resetToken) { _, _ in
            dismissKeyboard()
        }
        .onChange(of: replyingToName) { _, newTarget in
            if newTarget != nil {
                isInputFocused = true
            }
        }
    }

    private func dismissKeyboard() {
        isInputFocused = false
        #if canImport(UIKit)
        UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
        #endif
    }
}
