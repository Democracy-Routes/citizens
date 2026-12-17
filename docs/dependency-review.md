# Public Alpha dependency review

## Production npm advisories

A release-phase `npm audit --omit=dev` run reported eight high-severity package
entries and no critical entries. The entries group advisories affecting
`vue-i18n` and its Intlify dependencies 11.4.2, Vue/`@vue/server-renderer`
3.5.41, and `source-map-js` 1.2.1.

The review found no confirmed critical vulnerability in the released application:

- The application is a client-side Vite application, not a Vue server-rendered
  application. No `@vue/server-renderer` runtime path or SSR translation parsing
  is used.
- No `v-html`, `escapeParameter` or `sanitizeTranslatedHtml` path is used for
  translation content. QR images use data-URI image attributes rather than HTML
  injection. The reported Vue I18n HTML-sanitization issues therefore have no
  identified exposed call path in this release.
- `mergeLocaleMessage` is called only with the five statically bundled locale
  identifiers (`en`, `it`, `de`, `fr`, `es`) and packaged catalogue objects.
  Participants cannot supply locale objects or arbitrary locale identifiers to it.
- `source-map-js` is a build-time transitive dependency. The production server
  does not process participant-supplied source maps.

Patch releases are available upstream (`vue-i18n` 11.4.22 or later, Vue 3.5.42
or later, and `source-map-js` 1.2.2 or later). They were not applied automatically:
this release is limited to the stabilized candidate and necessary release work,
not a general dependency-modernization cycle. Dependency patch evaluation remains
in the hardening backlog and should be followed by the complete frontend suite.

A separate container scan identified critical authentication-hardening advisories
in the direct `PyJWT` dependency and vulnerabilities in the older FRP binary.
The release therefore updates **PyJWT to 2.14.0** and **FRP to 0.71.1**, matching
Nextcloud's current app-skeleton/HaRP version and checksums. These are focused
security corrections, not a general dependency update. Final Trivy results and
any remaining operating-system findings are recorded with the release evidence.

The broader install-time npm summary also includes development/test tooling.
Those packages are not copied into the production image and are not equivalent
to remotely exposed runtime dependencies.

## Source-history and artifact checks

Gitleaks 8.30.1 scanned 253 commits and the release worktree. Six findings were
reviewed: all are test/example fixtures, including a synthetic recorder token
used only with reserved `example.org` URLs. No production credentials, provider
keys, recordings, transcripts, databases or private audit reports were identified
in the outgoing source or image build context.

Container and dependency scan results are recorded with the release artifacts.

## Remaining container findings

The updated image has no critical PyJWT or FRP findings and no Trivy secret
findings. Three critical operating-system advisories remain without available
fixed packages: two in `libmbedcrypto16` and one in `libxml2`. These libraries
arrive through FFmpeg's RIST/XML dependency chain. Citizens invokes FFmpeg on
local audio/video files, not RIST network sessions or XML documents, and no
application call path to these TLS handshake or XML parser issues was identified.
The findings are retained in the hardening backlog rather than represented as
resolved or as proof of exploitability. High-severity OS and runtime advisories
also remain in the machine-readable report; no security certification is claimed.

This is an explicit verification limitation, not a hidden waiver. Fresh security
review should triage these packages when fixes become available.
