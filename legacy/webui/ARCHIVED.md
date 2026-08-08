# Archived WebUI

This directory is the frozen React/Vite interface from WCG 0.5.0-beta.5.

It remains in Git only for release archaeology and historical comparison. It is not mounted by
FastAPI, not built by CI, not packaged, and receives no feature, compatibility, dependency, or
security maintenance. The supported interface is `macos/`, the native SwiftUI application.

Do not copy fixes back into this tree. Diagnose current behavior through the SwiftUI client and the
API-only loopback backend.
