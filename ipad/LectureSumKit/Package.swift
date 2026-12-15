// swift-tools-version: 6.2
import PackageDescription

let package = Package(
    name: "LectureSumKit",
    platforms: [.iOS(.v26), .macOS(.v15)],
    products: [.library(name: "LectureSumKit", targets: ["LectureSumKit"])],
    targets: [
        .target(name: "LectureSumKit"),
        .testTarget(name: "LectureSumKitTests", dependencies: ["LectureSumKit"]),
    ],
    swiftLanguageModes: [.v6]
)
