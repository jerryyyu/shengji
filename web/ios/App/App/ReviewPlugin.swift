import Foundation
import Capacitor
import StoreKit
import UIKit
import os

/// Apple's rating sheet for the page (web/src/reviewPrompt.ts decides when):
/// - `request()` asks StoreKit to show it in the app's active window scene and
///   resolves `{requested}`: false when no scene is in the foreground, so
///   nothing was asked. StoreKit alone decides whether the sheet appears
///   (it shows it at most a few times a year, and never in TestFlight).
///   A made request also says the build's `environment`: "production" only
///   for an App Store receipt, "sandbox" for TestFlight's (or Xcode's), and
///   "unknown" with no receipt URL or another name. The page spends the
///   version's one ask on "production" alone.
/// Nothing about the player is read or sent; the log line carries no data.
@objc(ShengjiReviewPlugin)
public class ShengjiReviewPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "ShengjiReviewPlugin"
    public let jsName = "ShengjiReview"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "request", returnType: CAPPluginReturnPromise)
    ]

    private static let log = Logger(subsystem: "com.jerryyu.shengji", category: "review")

    /// Where this build came from, by its App Store receipt's file name; a
    /// sandbox receipt may be absent, so no URL identifies nothing.
    private static var environment: String {
        switch Bundle.main.appStoreReceiptURL?.lastPathComponent {
        case "receipt": return "production"
        case "sandboxReceipt": return "sandbox"
        default: return "unknown"
        }
    }

    @objc func request(_ call: CAPPluginCall) {
        DispatchQueue.main.async {
            guard let scene = self.bridge?.viewController?.view.window?.windowScene,
                  scene.activationState == .foregroundActive else {
                ShengjiReviewPlugin.log.info("review request skipped: no active scene")
                call.resolve(["requested": false])
                return
            }
            if #available(iOS 16.0, *) {
                AppStore.requestReview(in: scene)
            } else {
                SKStoreReviewController.requestReview(in: scene)
            }
            let environment = ShengjiReviewPlugin.environment
            ShengjiReviewPlugin.log.info("review requested (\(environment, privacy: .public))")
            call.resolve(["requested": true, "environment": environment])
        }
    }
}
