# Deoptfuscator v2.1.1

Packaging only: the code is the same as v2.1, and so are the results.

- **MCP Registry.** This release publishes the server to the official MCP
  Registry as `io.github.Gyoonus/deoptfuscator`, so registry-aware MCP
  clients can find and install it (`uvx deoptfuscator mcp`).
- **PyPI page.** Its install commands now use PyPI and the published Docker
  image; 2.1.0's page still showed the GitHub-based ones.

## Getting it

- **Claude Code:**
  `/plugin install deoptfuscator --marketplace Gyoonus/deoptfuscator`
- **Other MCP clients:** `uvx deoptfuscator mcp`, or
  `pip install deoptfuscator`. Needs Python 3.10 or later.
- **Tarballs:** `deoptfuscator-v2.1.1-linux-x86_64.tar.gz` (Ubuntu 24.04
  libraries, see `INSTALL.txt`) and `deoptfuscator-v2.1.1-macos-arm64.tar.gz`
  (Apple silicon, macOS 15 or later; download with `curl` or `gh`, or run
  `xattr -dr com.apple.quarantine` on the extracted directory after a
  browser download).
- **Docker** (linux/amd64):
  `docker run --rm -v "$PWD:/work" ghcr.io/gyoonus/deoptfuscator:v2.1.1 app.apk`

See the [v2.1 notes](https://github.com/Gyoonus/deoptfuscator/releases/tag/v2.1)
for what v2.1 added and the known limitations.
