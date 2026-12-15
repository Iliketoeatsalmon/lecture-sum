import LectureSumKit

/// iOS 27's SDK adds its own `Document` type, which makes a bare `Document`
/// ambiguous in files that import both SwiftUI and LectureSumKit.
/// A module-level alias shadows the imported names, so app code keeps meaning
/// the slide document from the Kit.
typealias Document = LectureSumKit.Document
