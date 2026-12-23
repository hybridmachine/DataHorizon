# macOS development disk image

Task 10 adds a source-bound, ad-hoc signed development DMG for macOS 15+ ARM64.
It contains DataHorizon.app and an Applications destination link. Installation
is a normal copy; the builder does not modify the user's Applications directory.

The builder requires committed source and a matching installed source stamp.
It verifies the app's strict resource signature, every Mach-O non-system library
reference resolves inside the app, and no deployed Mach-O minimum exceeds macOS
15. It packages the exact Git source archive and writes `SOURCES.md`, which links
to the exact source of Qt, CPython, the libraries inside the Python runtime and
the chart font. `SOURCES.md` is placed beside the image and inside it. The build
stops if a bundled Python library has no source entry, or if an entry lacks its
version, link or checksum. The manifest records exact sizes, SHA-256 values,
tested source and explicit qualification limits.

```sh
python3 tools/macos_installer.py --prefix /new/package --output /new/artifacts
```

The builder downloads nothing and does not check that the links still work.
Before a release, download each linked archive once, compare its checksum and
keep a private backup copy. The image is mounted read-only in an owned private path,
audited again, copied to a private installation prefix and subjected to relocated
GUI/managed CLI/SDK/service smoke with developer PATH overrides removed. The owned
mount is detached even when verification fails.

The builder compares the mounted and installed inventories of Qt frameworks
and plugins. It checks the GPL text, licensing guide, Qt and Python notices
and provenance, and the DejaVu font, metrics and license against the source
checkout. These checks detect missing and altered files. Review the source
coverage of embedded libraries separately before distribution.

The relocated SDK also previews and applies a managed SQL edit, approves a
synthetic workbook module, runs its transactional SQL macro and verifies Undo.
Only a disposable copy has its bundled interpreter removed to test startup
diagnostics. The test restores it before checking the missing service.

The development builder always uses ad-hoc signatures, independently of
the identities available on the build host. Its manifest retains `release_qualified=false`,
`developer_id_signed=false`, `notarized=false` and `clean_machine_qualified=false`.
Physical input, VoiceOver, signed first-launch Gatekeeper behavior and full
corresponding dependency-source/distribution review remain release gates. The
included Python full archive contains build artifacts/recipes and license data;
it is not a complete source tree for every bundled third-party library.

Do not publish a public release from this development artifact. Qualify the
final exact source and artifact on a clean Mac, complete matching dependency
source materials and distribution review, then sign/notarize with the owner's
Developer ID identity and repeat installation/launch tests before release.

The source `539172290e00a511d5f369956701fcb2bcf2a39e` produces a
73,013,503-byte DMG. Both installed and mounted audits verify all 28 Mach-O
files, internal non-system dependencies and strict signatures. Mounted-copy
GUI/managed CLI/SDK smoke passes with bundled Python and developer PATH removed;
the owned read-only image detaches successfully. A negative dependency test
replaces a copied app's QtCore reference with a missing external library and
requires rejection; the original bundle signature remains valid. The
[artifact manifest](evidence/task10-artifact.json) records exact source, sizes,
hashes and remaining gates.

The first image correctly failed its mounted signature check: shell-script CLI
signatures depended on filesystem attributes that did not survive the image
copy. A small native, relocatable CLI launcher now carries its signature in the
Mach-O executable; all managed CLI checks pass after mounting and copying.
The hosted minimum-Python run also exposed a remaining single-slot HTTP fixture
race after a complete response; the fixture now waits for handler socket teardown
before its next admission. Service limits and unknown-outcome behavior are
unchanged, and all six focused HTTP-limit checks pass.

Hosted macOS [run 42559785839](https://github.com/hybridmachine/DataHorizon/actions/runs/42559785839)
passes all three jobs, Cocoa scales 1/2 and installed smoke. The local bundled
service suite runs 464 tests successfully (19 optional skips). The
[verification record](evidence/task10-verification.json) identifies the exact
tested implementation and intentionally incomplete release gates.
