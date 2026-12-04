# FME MCP - Installation & Setup Guide

**FME MCP** (`fme-mcp`) is designed for quick deployment across enterprise GIS environments, developer workstations, and container infrastructure.

Whether you have a full Python development environment or a workstation with Safe Software FME Form installed, **FME MCP** works out of the box.

---

## 🚀 1-Command Universal Installation (Recommended)

The fastest way to install and configure **FME MCP** on your workstation with **ZERO external dependencies** (no Python, no `uv`, and no `uvx` needed):

### Windows (PowerShell)

Open PowerShell (no administrator privileges required) and run:

```powershell
irm https://raw.githubusercontent.com/mwjouini/fme-mcp/main/scripts/install.ps1 | iex
```

### Linux / macOS (Bash)

Open your terminal and run:

```bash
curl -fsSL https://raw.githubusercontent.com/mwjouini/fme-mcp/main/scripts/install.sh | bash
```

> **Security Tip:** For high-assurance environments, download and inspect the installer script first, or download the release binary alongside its `.sha256` checksum from [GitHub Releases](https://github.com/mwjouini/fme-mcp/releases/latest).

---

### ✨ How the Universal Installer Works

The 1-command installer automates the setup lifecycle:

1. **Zero External Dependencies**:
   - You do **NOT** need Python, `uv`, `pip`, or git pre-installed.
   - Everything installs in user-space (`%LOCALAPPDATA%\fme-mcp\bin` on Windows or `~/.local/share/fme-mcp/bin` on Linux/macOS) — **no administrator / UAC elevation required**.

2. **Native FME Form Engine Detection**:
   - Queries the Windows Registry (`HKLM` and `HKCU` Safe Software keys), environment variables (`FME_MCP_FME_DIR`, `FME_DIR`, `FME_HOME`), and standard installation paths (`C:\Program Files\FME*`, `/opt/fme*`, `/Library/FME*`).
   - Verifies `.sha256` checksums on downloaded standalone release binaries (or configures FME's bundled Python if `-PreferFmePython` / `--prefer-fme-python` is passed).

3. **Automatic AI MCP Client Configuration**:
   - Discovers installed AI IDEs and assistants, merging the MCP configuration without overwriting existing servers:
     - **Claude Desktop**: `%APPDATA%\Claude\claude_desktop_config.json` (Windows), `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS), or `~/.config/Claude/claude_desktop_config.json` (Linux).
     - **Cursor**: `~/.cursor/mcp.json`.
     - **Antigravity**: Antigravity MCP config (`~/.gemini/antigravity/mcp_config.json`).
     - **VS Code**: Claude Code / Cline / Roo Code MCP server definitions.
     - **Windsurf**: `~/.codeium/windsurf/mcp_config.json`.

4. **Automated Verification**:
   - Runs `fme-mcp doctor` at the end of installation to confirm FME Form detection, `fmeobjects` availability, and FME Flow status.

---

## 📦 Standalone Binary Releases (No Python Required)

If you prefer to manually download the executable or run on an air-gapped machine:

1. Head to the [GitHub Releases](https://github.com/mwjouini/fme-mcp/releases/latest) page.
2. Download the pre-built single-file binary and `.sha256` file for your operating system:
   - **Windows (x64)**: `fme-mcp-windows-x64.exe`
   - **Linux (x64)**: `fme-mcp-linux-x64`
   - **macOS (ARM64)**: `fme-mcp-macos-arm64`
3. Verify the SHA-256 checksum, place the binary in your `PATH`, and test with:
   ```bash
   fme-mcp doctor
   ```

---

## ⚡ Developer & Package Manager Methods

If you have Python (`>=3.10`) or `uv` installed:

### Option A: Ephemeral Execution with `uvx`

```bash
uvx fme-mcp serve --transport stdio
```

To run diagnostics:
```bash
uvx fme-mcp doctor
```

### Option B: Standard `pip` Installation

```bash
pip install fme-mcp
fme-mcp doctor
```

---

## 🐳 Docker & Container Deployment

For server or Kubernetes environments, deploy **FME MCP** using the container image over Streamable HTTP:

```bash
docker run -d \
  --name fme-mcp \
  -p 127.0.0.1:8000:8000 \
  -e FME_MCP_TRANSPORT=streamable-http \
  -e FME_MCP_AUTH_MODE=api_key \
  -e FME_MCP_API_KEY="replace-with-strong-random-token" \
  -e FME_MCP_FME_FLOW_ENABLED=true \
  -e FME_MCP_FME_FLOW_URL="https://fme-flow.your-org.com" \
  -e FME_MCP_FME_FLOW_TOKEN="your-fme-flow-api-token" \
  -e FME_MCP_ALLOWED_DIRS="/app/data" \
  -v fme_data:/app/data \
  ghcr.io/mwjouini/fme-mcp:latest
```

---

## 🔍 Verification: Running `fme-mcp doctor`

Run the built-in diagnostic command to verify that your installation is healthy:

```bash
fme-mcp doctor
```

Example diagnostic output:

```text
╭─ fme-mcp Environment Diagnostic ─╮
│ fme-mcp Environment Diagnostic   │
╰──────────────────────────────────╯
             Diagnostic Checks
┏━━━━━━━━━━━━━━━━┳━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Component      ┃ Status   ┃ Details                                      ┃
┡━━━━━━━━━━━━━━━━╇━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ fme-mcp        │ OK       │ v1.1.0                                       │
│ FME Form       │ DETECTED │ FME 2025.2                                   │
│ fme.exe Path   │ OK       │ C:\Program Files\FME\fme.exe                 │
│ Licence        │ OK       │ FME Desktop Database Edition                 │
│ fmeobjects API │ BOUND    │ C-extension loaded successfully              │
│ FME Flow API   │ DISABLED │ Not configured                               │
└────────────────┴──────────┴──────────────────────────────────────────────┘
```

---

## 🔌 Manual Client Configuration Reference

If you did not use the 1-command installer, add the following snippet to your client configuration:

### Claude Desktop (`%APPDATA%\Claude\claude_desktop_config.json`)
```json
{
  "mcpServers": {
    "fme-mcp": {
      "command": "fme-mcp",
      "args": ["serve", "--transport", "stdio"]
    }
  }
}
```

### Cursor & Windsurf (`~/.cursor/mcp.json` / `~/.codeium/windsurf/mcp_config.json`)
```json
{
  "mcpServers": {
    "fme-mcp": {
      "command": "fme-mcp",
      "args": ["serve", "--transport", "stdio"]
    }
  }
}
```

### Antigravity & VS Code (Cline / Roo Code)
```json
{
  "mcpServers": {
    "fme-mcp": {
      "command": "fme-mcp",
      "args": ["serve", "--transport", "stdio"]
    }
  }
}
```

---

## 🛠️ Troubleshooting & FAQs

### PowerShell Execution Policy Error
If PowerShell blocks script execution, scope the bypass to the current process:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
irm https://raw.githubusercontent.com/mwjouini/fme-mcp/main/scripts/install.ps1 | iex
```

### FME Form in Non-Standard Path
If your FME Form is installed in a custom location, set `FME_MCP_FME_DIR` (or `FME_DIR`) before running:

```powershell
$env:FME_MCP_FME_DIR = "D:\CustomSoftware\FME"
irm https://raw.githubusercontent.com/mwjouini/fme-mcp/main/scripts/install.ps1 | iex
```

### Corporate Proxy Settings
If your organisation routes outbound traffic through an HTTP/HTTPS proxy:

```powershell
$env:HTTP_PROXY = "http://proxy.your-company.com:8080"
$env:HTTPS_PROXY = "http://proxy.your-company.com:8080"
irm https://raw.githubusercontent.com/mwjouini/fme-mcp/main/scripts/install.ps1 | iex
```

### No Administrator Rights
The 1-command installer does **not** require administrative privileges. It writes to user-level directories (`%LOCALAPPDATA%`, `%APPDATA%`, or `~/.local`) and updates the user's `PATH` safely.
