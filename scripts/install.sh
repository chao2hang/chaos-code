#!/usr/bin/env bash
# Install Chaos CLI from GitHub Releases and put it on PATH.
#
# Layout matches `chaos update` (auto_update::install_gh_release):
#   ~/.chaos/downloads/chaos-<ver>-<platform>   # versioned binary
#   ~/.chaos/bin/chaos  -> ../downloads/...     # relative symlink
#   ~/.chaos/bin/agent  -> ../downloads/...     # alias
#   ~/.chaos/downloads/chaos-latest -> versioned name
#
# One-liner (latest):
#   curl -fsSL https://raw.githubusercontent.com/chao2hang/chaos-code/main/scripts/install.sh | bash
#
# Pin a version:
#   curl -fsSL .../install.sh | bash -s -- --version 0.2.113
#   CHAOS_VERSION=0.2.113 bash install.sh
#
# Verification:
#   CHAOS_SKIP_CHECKSUM=1   Skip the SHA256 check (not recommended)
#   CHAOS_SKIP_SIGNATURE=1  Skip the Ed25519 signature check (not recommended)
#
# Options:
#   --version X.Y.Z   Release version without leading v (default: latest)
#   --dir DIR         Install directory (default: ~/.chaos/bin or $CHAOS_HOME/bin)
#   --no-path         Do not modify shell rc / PATH
#   --force           Re-download even if the target version is already installed
#   -h, --help        Show help
#
# Existing installs are upgraded in place when the resolved version differs.
# Same-version installs are skipped (use --force to re-fetch).
#
# Download acceleration (China / restricted networks):
#   CHAOS_GITHUB_MIRROR=https://ghfast.top   # custom prefix; tried first
#   CHAOS_CN=1                               # prefer public mirrors before origin
#   CHAOS_MIRROR_FIRST=1                     # same as CHAOS_CN=1
# Mirrors rewrite https://github.com/... → ${mirror}/https://github.com/...
# Checksums still verify the binary; a bad mirror cannot install silently.
#
# Stall guard (a mirror that trickles bytes forever is not waited on forever):
#   CHAOS_DOWNLOAD_MIN_BPS=1024              # avg B/s floor; 0 removes the cap
#   CHAOS_DOWNLOAD_STALL_SECS=45             # window the floor is averaged over
set -euo pipefail

REPO="${CHAOS_REPO:-chao2hang/chaos-code}"
BIN_NAME="chaos"
VERSION="${CHAOS_VERSION:-}"
INSTALL_DIR=""
MODIFY_PATH=1
FORCE=0

# Public ghproxy-style mirrors (prefix + full origin URL). Order is a best-effort
# default; any may go offline. Users should set CHAOS_GITHUB_MIRROR when possible.
DEFAULT_GITHUB_MIRRORS=(
  "https://ghfast.top"
  "https://ghproxy.net"
  "https://mirror.ghproxy.com"
)

# Public half of the release signing keypair. The private half is an Actions secret
# and never appears here; this value is public by design -- it is also a public
# repository variable and is compiled into released binaries via CHAOS_SIGNING_PUBLIC_KEY,
# and scripts/verify-release-signature.sh checks a published release against it.
# scripts/ci/test-installer-signature-policy.py checks install.sh, install.ps1 and
# install.bat carry the same value. A fork that signs its own releases overrides it
# by exporting CHAOS_SIGNING_PUBLIC_KEY.
DEFAULT_SIGNING_PUBLIC_KEY='A+938NxEPRqBrn6P/393upsO4Arcdwt3/H6F2eC8aHM='

usage() {
  # Under `curl ... | bash -s -- --help` there is no script file to read
  # ($0 is "bash"), so only self-read when $0 is a real file.
  if [[ -f "$0" ]]; then
    # Print the leading comment block (everything but the shebang) rather than a hard
    # coded line range: a range has to be bumped in step with every added line, and a
    # stale one silently truncates --help with no error anywhere.
    awk 'NR == 1 { next } /^#/ { sub(/^# ?/, ""); print; next } { exit }' "$0"
  else
    cat <<'EOF'
Install Chaos CLI from GitHub Releases and put it on PATH.

Options:
  --version X.Y.Z   Release version without leading v (default: latest)
  --dir DIR         Install directory (default: ~/.chaos/bin or $CHAOS_HOME/bin)
  --no-path         Do not modify shell rc / PATH
  --force           Re-download even if already on the target version
  -h, --help        Show help

Existing installs are upgraded in place when the version differs.

Environment:
  CHAOS_VERSION           Pin a version (same as --version)
  CHAOS_SKIP_CHECKSUM=1   Skip SHA256 verification (not recommended)
  CHAOS_SKIP_SIGNATURE=1   Skip Ed25519 signature verification (not recommended)
  CHAOS_GITHUB_MIRROR     Mirror prefix, e.g. https://ghfast.top (tried first)
  CHAOS_CN=1              Prefer public GitHub mirrors (for slow/blocked GitHub)
  CHAOS_MIRROR_FIRST=1    Same as CHAOS_CN=1

Downloads:
  CHAOS_DOWNLOAD_MIN_BPS     Abort a transfer averaging under this B/s (0 = no cap)
  CHAOS_DOWNLOAD_STALL_SECS  Seconds the above floor is averaged over (default 45)
EOF
  fi
  exit 0
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --version)
      VERSION="${2:-}"
      shift 2
      ;;
    --version=*)
      VERSION="${1#*=}"
      shift
      ;;
    --dir)
      INSTALL_DIR="${2:-}"
      shift 2
      ;;
    --dir=*)
      INSTALL_DIR="${1#*=}"
      shift
      ;;
    --no-path)
      MODIFY_PATH=0
      shift
      ;;
    --force)
      FORCE=1
      shift
      ;;
    -h|--help)
      usage
      ;;
    *)
      echo "unknown option: $1" >&2
      exit 2
      ;;
  esac
done

need_cmd() {
  command -v "$1" >/dev/null 2>&1 || {
    echo "error: required command not found: $1" >&2
    exit 1
  }
}

need_cmd curl
need_cmd uname
need_cmd mktemp

# SHA256 helper: coreutils on Linux, `shasum` on macOS. Emits the bare hex digest.
sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  else
    return 1
  fi
}

# Prefer CHAOS_HOME / existing layout, same dual-read idea as the npm postinstall.
resolve_home() {
  if [[ -n "${CHAOS_HOME:-}" ]]; then
    echo "$CHAOS_HOME"
    return
  fi
  if [[ -n "${GROK_HOME:-}" ]]; then
    echo "$GROK_HOME"
    return
  fi
  local home chaos grok
  home="${HOME:-}"
  [[ -n "$home" ]] || home="$(eval echo ~)"
  chaos="$home/.chaos"
  grok="$home/.grok"
  if [[ -d "$chaos" ]]; then
    echo "$chaos"
  elif [[ -d "$grok" ]]; then
    echo "$grok"
  else
    echo "$chaos"
  fi
}

# Populate OS_KEY / ARCH_KEY / PLATFORM / ASSET for this host.
# ASSET matches GitHub release names (chaos-linux-x64).
# PLATFORM matches auto-update storage names (linux-x86_64).
detect_platform() {
  local os arch
  os="$(uname -s | tr '[:upper:]' '[:lower:]')"
  arch="$(uname -m)"
  case "$os" in
    linux) OS_KEY=linux ;;
    darwin) OS_KEY=darwin ;;
    mingw*|msys*|cygwin*)
      echo "error: use PowerShell scripts/install.ps1 on Windows" >&2
      exit 1
      ;;
    *)
      echo "error: unsupported OS: $os" >&2
      exit 1
      ;;
  esac
  case "$arch" in
    x86_64|amd64)
      ARCH_KEY=x64
      ARCH_STORAGE=x86_64
      ;;
    aarch64|arm64)
      ARCH_KEY=arm64
      ARCH_STORAGE=aarch64
      ;;
    *)
      echo "error: unsupported arch: $arch" >&2
      exit 1
      ;;
  esac
  # auto-update stores downloads as chaos-<ver>-macos-aarch64 on Darwin.
  if [[ "$OS_KEY" == "darwin" ]]; then
    PLATFORM="macos-${ARCH_STORAGE}"
  else
    PLATFORM="${OS_KEY}-${ARCH_STORAGE}"
  fi
  ASSET="chaos-${OS_KEY}-${ARCH_KEY}"
}

# Atomic-ish symlink replace: write temp link then mv over DEST.
# Works when DEST is missing, a symlink, or a regular file (install.sh
# historically left a bare binary; chaos update expects a symlink).
atomic_symlink() {
  local target="$1"
  local dest="$2"
  local tmp
  tmp="$(mktemp "${dest}.XXXXXX.tmp-link")"
  rm -f "$tmp"
  ln -s "$target" "$tmp"
  mv -f "$tmp" "$dest"
}

# Prefix-style mirror: https://ghfast.top/ + https://github.com/...
apply_url_mirror() {
  local mirror="$1"
  local url="$2"
  mirror="${mirror%/}"
  echo "${mirror}/${url}"
}

# Emit candidate download URLs for a github.com or api.github.com origin URL.
# Order: user mirror → (optional public mirrors) → origin → remaining mirrors.
_push_cand() {
  # args: cand; uses outer `seen` / `out` via nameref-style globals set by caller
  local c="$1"
  [[ -n "$c" ]] || return 0
  case "$seen" in
    *"|${c}|"*) return 0 ;;
  esac
  seen="${seen}${c}|"
  out+=("$c")
}

github_url_candidates() {
  local origin_url="$1"
  local prefer_mirrors=0
  local m
  # `seen` / `out` intentionally non-local so _push_cand can append.
  seen="|"
  out=()

  if [[ "${CHAOS_CN:-0}" == "1" || "${CHAOS_MIRROR_FIRST:-0}" == "1" ]]; then
    prefer_mirrors=1
  fi

  if [[ -n "${CHAOS_GITHUB_MIRROR:-}" ]]; then
    _push_cand "$(apply_url_mirror "${CHAOS_GITHUB_MIRROR}" "$origin_url")"
  fi

  if [[ "$prefer_mirrors" -eq 1 ]]; then
    for m in "${DEFAULT_GITHUB_MIRRORS[@]}"; do
      _push_cand "$(apply_url_mirror "$m" "$origin_url")"
    done
    _push_cand "$origin_url"
  else
    _push_cand "$origin_url"
    for m in "${DEFAULT_GITHUB_MIRRORS[@]}"; do
      _push_cand "$(apply_url_mirror "$m" "$origin_url")"
    done
  fi

  printf '%s\n' "${out[@]}"
}

# Download origin_url to dest, trying mirrors on failure. Prints the URL that
# succeeded to stdout on success (caller may ignore). Connect timeout is short
# so a blocked github.com fails over quickly.
download_github() {
  local origin_url="$1"
  local dest="$2"
  local connect_timeout="${3:-12}"
  local max_time="${4:-0}"
  # A released artifact is over 150 MB, so anything under this is a truncated transfer
  # or a proxy body, not the binary. install.ps1 has always applied the same floor;
  # without it a 200 with a short body reached the checksum step and failed there for a
  # reason that pointed at the wrong thing.
  local min_bytes="${5:-1}"
  # A stalled transfer is the other way to lose an hour: no max-time on the binary means
  # a mirror that trickles bytes forever is waited on forever. --speed-limit aborts when
  # the average over --speed-time seconds falls under the floor, which still lets a slow
  # but moving connection finish. Measured 2026-10-04 with curl 7.81.0 against an endpoint
  # feeding one 1 KiB chunk per second: under a floor of 2048 B/s over 2 s it came back
  # aborted at 9.2 s with 3072 bytes in hand (exit 28), with no floor it was still going
  # when the probe gave up at 25 s, and a 128 KiB/s feed of 1 MiB finished untouched in
  # 7.0 s. Set CHAOS_DOWNLOAD_MIN_BPS=0 to remove the floor.
  local min_bps="${CHAOS_DOWNLOAD_MIN_BPS:-1024}"
  local stall_secs="${CHAOS_DOWNLOAD_STALL_SECS:-45}"
  # Garbage must not reach `[[ -gt ]]`: under `set -u` a non-numeric name there is an
  # "unbound variable" abort inside the mirror loop, the one place a user is watching.
  case "$min_bps" in ''|*[!0-9]*) min_bps=1024 ;; esac
  case "$stall_secs" in ''|*[!0-9]*) stall_secs=45 ;; esac
  local cand http_code size curl_rc elapsed kept limits curl_args=()
  local last_err="" reasons=""

  curl_args=(-fL --retry 2 --retry-delay 1 --connect-timeout "$connect_timeout")
  if [[ "$max_time" -gt 0 ]]; then
    curl_args+=(--max-time "$max_time")
  fi
  if [[ "$min_bps" -gt 0 ]]; then
    curl_args+=(--speed-limit "$min_bps" --speed-time "$stall_secs")
  fi

  while IFS= read -r cand; do
    [[ -n "$cand" ]] || continue
    rm -f "$dest"
    echo "  try: ${cand}" >&2
    curl_rc=0
    elapsed="$SECONDS"
    http_code="$(
      curl "${curl_args[@]}" -o "$dest" -w '%{http_code}' "$cand" 2>/dev/null
    )" || curl_rc=$?
    elapsed=$(( SECONDS - elapsed ))
    # curl's -w output is not a verdict by itself. Measured 2026-10-04 against the
    # trickling endpoint: the abort exits 28 and `%{http_code}` still prints 200, so
    # trusting the code alone turned a stalled mirror into an accepted 200 whose body
    # was then rejected as "too small" -- the wrong reason, and one that hid the stall.
    # Only an otherwise-successful code is overridden; a real 404 stays a 404, because
    # the status is the reason there and replacing it with "000" would lose information.
    if [[ "$curl_rc" -ne 0 && "$http_code" == "200" ]]; then
      http_code="000"
    fi
    if [[ "$http_code" == "200" ]]; then
      # `|| true` keeps the `size=0` fallback below reachable: under `set -euo pipefail`
      # a failing `wc` propagates out of the assignment and ends the script, so the
      # candidate-skipping this loop exists to do would never happen. Measured on
      # 2026-10-04 with a `wc` that exits 1: install.sh died inside the mirror loop with
      # no "download failed" report. A broken size probe should mean "too small, try the
      # next mirror", which is exactly what the fallback encodes.
      size="$(wc -c < "$dest" 2>/dev/null | tr -d '[:space:]' || true)"
      [[ -n "$size" ]] || size=0
      if [[ "$size" -lt "$min_bytes" ]]; then
        last_err="too small (${size} bytes) from ${cand}"
        reasons="${reasons}${last_err}"$'\n'
        rm -f "$dest"
        continue
      fi
      # Reject tiny HTML error pages from broken proxies
      if head -c 16 "$dest" 2>/dev/null | grep -qi '<!DOCTYPE\|<html'; then
        last_err="HTML response from ${cand}"
        reasons="${reasons}${last_err}"$'\n'
        rm -f "$dest"
        continue
      fi
      # The mirror that answered at all is the interesting one, and it is not in the
      # success line. Without this the user sees only the URL that won and has no way to
      # tell a dead mirror from one that served a truncated body -- the difference that
      # decides whether to set CHAOS_GITHUB_MIRROR by hand next time.
      if [[ -n "$reasons" ]]; then
        printf '%s' "$reasons" | awk 'NF && !seen[$0]++ { print "  skipped: " $0 }' | head -4 >&2
      fi
      echo "$cand"
      return 0
    fi
    if [[ "$curl_rc" == "28" ]]; then
      # curl reports 28 for the connect timeout, --max-time and the speed floor alike, so
      # the message names the timers that were actually armed instead of guessing which
      # one fired. Bytes in hand does settle one case for certain: the connection was up,
      # so with no --max-time armed the floor is the only thing that can have stopped it.
      kept="$(wc -c < "$dest" 2>/dev/null | tr -d '[:space:]' || true)"
      [[ -n "$kept" ]] || kept=0
      if [[ "$min_bps" -gt 0 ]]; then
        limits="stall floor ${min_bps} B/s over ${stall_secs}s"
      else
        limits="no stall floor"
      fi
      if [[ "$max_time" -gt 0 ]]; then
        limits="${limits}, max-time ${max_time}s"
      fi
      if [[ "$min_bps" -gt 0 && "$max_time" -eq 0 && "$kept" -gt 0 ]]; then
        last_err="stalled under ${min_bps} B/s for ${stall_secs}s from ${cand} (${kept} bytes in ${elapsed}s)"
      elif [[ "$kept" -gt 0 ]]; then
        last_err="timed out after ${elapsed}s with ${kept} bytes from ${cand} (${limits})"
      else
        last_err="no bytes in ${elapsed}s from ${cand} (${limits}, connect timeout ${connect_timeout}s)"
      fi
    elif [[ "$http_code" != "000" && "$http_code" != "200" ]]; then
      # A real status is the reason here, and it survives curl's own exit code: a 404
      # through `-f` exits 22, and replacing "HTTP 404" with that number would drop the
      # one fact the user needs.
      last_err="HTTP ${http_code} from ${cand}"
    elif [[ "$curl_rc" != "0" ]]; then
      last_err="curl exit ${curl_rc} from ${cand}"
    else
      last_err="HTTP ${http_code} from ${cand}"
    fi
    reasons="${reasons}${last_err}"$'\n'
    rm -f "$dest"
  done < <(github_url_candidates "$origin_url")

  echo "error: download failed for ${origin_url}" >&2
  # Every distinct reason, in order: the candidate that answered at all -- an HTML
  # error page, a 404, a truncated body -- is the one worth reading, and origin is
  # tried last, so reporting only the final failure hides it.
  printf '%s' "$reasons" | awk 'NF && !seen[$0]++ { print "  why: " $0 }' | head -4 >&2
  echo "  last: ${last_err}" >&2
  echo "  tip: set CHAOS_GITHUB_MIRROR=https://ghfast.top  or  CHAOS_CN=1" >&2
  return 1
}

latest_version() {
  # Prefer the latest non-draft release tag via GitHub API; fall back to releases/latest redirect.
  # Tries mirrors when origin is slow/blocked (same candidate list as downloads).
  local tag cand body tmp
  tmp="$(mktemp)"
  while IFS= read -r cand; do
    [[ -n "$cand" ]] || continue
    if curl -fsSL --connect-timeout 10 --max-time 30 -o "$tmp" "$cand" 2>/dev/null; then
      tag="$(
        sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$tmp" | head -1
      )"
      if [[ -n "$tag" ]]; then
        rm -f "$tmp"
        echo "${tag#v}"
        return 0
      fi
    fi
  done < <(github_url_candidates "https://api.github.com/repos/${REPO}/releases/latest")

  while IFS= read -r cand; do
    [[ -n "$cand" ]] || continue
    tag="$(
      curl -fsSLI --connect-timeout 10 --max-time 30 "$cand" 2>/dev/null \
        | tr -d '\r' \
        | sed -n 's|^[Ll]ocation: .*tag/\([^/]*\)$|\1|p' \
        | head -1
    )" || true
    if [[ -n "$tag" ]]; then
      rm -f "$tmp"
      echo "${tag#v}"
      return 0
    fi
  done < <(github_url_candidates "https://github.com/${REPO}/releases/latest")

  rm -f "$tmp"
  echo "error: could not resolve latest release for ${REPO}" >&2
  echo "  tip: pass --version X.Y.Z, or set CHAOS_CN=1 / CHAOS_GITHUB_MIRROR=..." >&2
  exit 1
}

append_path_line() {
  local rc="$1"
  local line="$2"
  local marker="# chaos-code PATH"
  mkdir -p "$(dirname "$rc")"
  touch "$rc"
  if grep -Fqs "$marker" "$rc" 2>/dev/null || grep -Fqs "$line" "$rc" 2>/dev/null; then
    echo "PATH already configured in $rc"
    return
  fi
  {
    echo ""
    echo "$marker"
    echo "$line"
  } >>"$rc"
  echo "appended PATH export to $rc"
}

configure_path() {
  local dir="$1"
  local export_line="export PATH=\"${dir}:\$PATH\""
  local shell_name rc
  shell_name="$(basename "${SHELL:-bash}")"

  case "$shell_name" in
    zsh)
      rc="${ZDOTDIR:-$HOME}/.zshrc"
      ;;
    bash)
      if [[ -f "$HOME/.bashrc" ]]; then
        rc="$HOME/.bashrc"
      else
        rc="$HOME/.bash_profile"
      fi
      ;;
    fish)
      rc="${XDG_CONFIG_HOME:-$HOME/.config}/fish/config.fish"
      export_line="fish_add_path ${dir}"
      ;;
    *)
      rc="$HOME/.profile"
      ;;
  esac

  append_path_line "$rc" "$export_line"

  # Ensure current process can run chaos immediately when possible.
  case ":${PATH}:" in
    *":${dir}:"*) ;;
    *) export PATH="${dir}:$PATH" ;;
  esac
}

detect_platform
if [[ -z "$VERSION" ]]; then
  VERSION="$(latest_version)"
fi
VERSION="${VERSION#v}"

CHAOS_HOME="$(resolve_home)"
if [[ -z "$INSTALL_DIR" ]]; then
  INSTALL_DIR="${CHAOS_HOME}/bin"
fi
DOWNLOAD_DIR="${CHAOS_HOME}/downloads"
STORED_NAME="chaos-${VERSION}-${PLATFORM}"
STORED_PATH="${DOWNLOAD_DIR}/${STORED_NAME}"

ORIGIN_URL="https://github.com/${REPO}/releases/download/v${VERSION}/${ASSET}"
SUMS_ORIGIN="https://github.com/${REPO}/releases/download/v${VERSION}/SHA256SUMS"
SIG_ORIGIN="https://github.com/${REPO}/releases/download/v${VERSION}/${ASSET}.sig"
DEST="${INSTALL_DIR}/${BIN_NAME}"
AGENT_DEST="${INSTALL_DIR}/agent"

echo "Chaos installer"
echo "  repo:    ${REPO}"
echo "  version: ${VERSION}"
echo "  asset:   ${ASSET}"
echo "  store:   ${STORED_PATH}"
echo "  dest:    ${DEST} -> ../downloads/${STORED_NAME}"
echo "  origin:  ${ORIGIN_URL}"
if [[ -n "${CHAOS_GITHUB_MIRROR:-}" ]]; then
  echo "  mirror:  ${CHAOS_GITHUB_MIRROR} (CHAOS_GITHUB_MIRROR)"
elif [[ "${CHAOS_CN:-0}" == "1" || "${CHAOS_MIRROR_FIRST:-0}" == "1" ]]; then
  echo "  mirror:  public list first (CHAOS_CN/CHAOS_MIRROR_FIRST)"
else
  echo "  mirror:  origin first, then public fallbacks"
fi

# Default is upgrade-in-place. --force re-downloads even when the target
# version is already installed (useful after a corrupt download).
if [[ -e "$DEST" && "$FORCE" -ne 1 ]]; then
  if [[ -x "$DEST" ]]; then
    cur="$("$DEST" --version 2>/dev/null || true)"
    if [[ -n "$cur" && "$cur" == *"${VERSION}"* ]]; then
      echo "already installed: $cur"
      if [[ "$MODIFY_PATH" -eq 1 ]]; then
        configure_path "$INSTALL_DIR"
      fi
      echo "done. open a new terminal, or in this session:"
      echo "  export PATH=\"${INSTALL_DIR}:\$PATH\""
      echo "  chaos --version"
      exit 0
    fi
    if [[ -n "$cur" ]]; then
      echo "upgrading existing install: ${cur} -> ${VERSION}"
    else
      echo "replacing existing binary at ${DEST}"
    fi
  else
    echo "replacing existing path at ${DEST}"
  fi
fi

mkdir -p "$INSTALL_DIR" "$DOWNLOAD_DIR"
TMP="$(mktemp "${DOWNLOAD_DIR}/${STORED_NAME}.XXXXXX.tmp")"
cleanup() { rm -f "$TMP"; }
trap cleanup EXIT

# --- Release-signature verification ------------------------------------------
# Ed25519 (RFC 8032, raw -- no pre-hash). The .sig sidecar is the bare base64
# of a 64-byte signature over the artifact bytes; the signing key is the bare
# base64 of 32 raw public-key bytes. OpenSSL verifies it with no extra runtime
# installed -- the raw key is first wrapped into a standard SPKI structure,
# the one key form openssl accepts. python3's cryptography package stays as
# the fallback for openssl builds without Ed25519 support (LibreSSL). Which
# one runs is decided below, before any download starts.

# One Ed25519 verification. $1 base64 public key, $2 data file, $3 .sig sidecar.
# Uses the $OPENSSL_RAWIN invocation shape chosen by openssl_ed25519_usable():
# OpenSSL >= 3.0 wants -rawin for Ed25519, 1.1.1 takes the message directly.
openssl_ed25519_verify() {
  local key_b64="$1" data="$2" sig_file="$3" work rc
  work="$(mktemp -d)" || return 1
  if ! printf '\x30\x2a\x30\x05\x06\x03\x2b\x65\x70\x03\x21\x00' > "$work/pub.der" \
     || ! printf '%s' "$key_b64" | tr -d '[:space:]' | openssl base64 -d -A >> "$work/pub.der" 2>/dev/null \
     || ! tr -d '[:space:]' < "$sig_file" | openssl base64 -d -A > "$work/sig.raw" 2>/dev/null \
     || ! openssl pkey -pubin -inform DER -in "$work/pub.der" -out "$work/pub.pem" 2>/dev/null; then
    rm -rf "$work"
    return 1
  fi
  if [[ "$OPENSSL_RAWIN" == "1" ]]; then
    openssl pkeyutl -verify -pubin -inkey "$work/pub.pem" -sigfile "$work/sig.raw" -rawin -in "$data" >/dev/null 2>&1
  else
    openssl pkeyutl -verify -pubin -inkey "$work/pub.pem" -sigfile "$work/sig.raw" -in "$data" >/dev/null 2>&1
  fi
  rc=$?
  rm -rf "$work"
  return "$rc"
}

# Self-test before this host's openssl is trusted as the verifier: it must
# accept a known-good RFC 8032 vector and reject a one-bit mutation of it
# (the vector is RFC 8032 test 2 over a one-byte message, with the sidecars
# in the same bare-base64 form the release .sig files use). A version check
# cannot make this call -- LibreSSL builds advertise versions that do not say
# whether pkeyutl can do Ed25519 -- so the probe decides. The message carries
# an actual byte on purpose: a zero-byte probe input is the one shape whose
# pkeyutl handling has moved between openssl builds, and a probe that trips
# on a capable build demotes it to the python3 fallback -- or refuses to
# install at all on a distro without python3-cryptography. The artifact the
# probe vouches for is never zero-byte either.
openssl_ed25519_usable() {
  local work key_b64 shape
  work="$(mktemp -d)" || return 1
  printf 'r' > "$work/msg" || { rm -rf "$work"; return 1; }
  printf '%s' 'kqAJqfDUyrhyDoILX2QlQKKye1QWUD+Ps3YiI+vbadoIWsHkPhWZbkWPNhPQ8R2MOHsurrQwKu6wDSkWErsMAA==' > "$work/good.sig" || { rm -rf "$work"; return 1; }
  printf '%s' 'kqAJqfDUyrhyDoILX2QlQKKye1QWUD+Ps3YiI+vbadoIWsHkPhWZbkWPNhPQ8R2MOHsurrQwKu6wDSkWErsMAQ==' > "$work/bad.sig" || { rm -rf "$work"; return 1; }
  key_b64='PUAXw+hDiVqStwqnTRt+vJyYLM8uxJaMwM1V8Sr0Zgw='
  for shape in 1 0; do
    OPENSSL_RAWIN="$shape"
    if openssl_ed25519_verify "$key_b64" "$work/msg" "$work/good.sig"; then
      # A tool that accepts the mutated signature is unusable at any shape.
      if openssl_ed25519_verify "$key_b64" "$work/msg" "$work/bad.sig"; then
        break
      fi
      rm -rf "$work"
      return 0
    fi
  done
  rm -rf "$work"
  return 1
}

# Resolve the signing key and check the verification tools BEFORE the download.
# The artifact is 150 MB+; someone who has no way to verify it should find out in
# the first second, not after a full transfer.
require_signature_prerequisites() {
  if [[ "${CHAOS_SKIP_SIGNATURE:-0}" == "1" ]]; then
    return 0
  fi
  # Unset means "use the key this script ships with". Set-but-empty is a caller
  # mistake and stays an error, so the fail-closed guard below is reachable.
  signing_pubkey="${CHAOS_SIGNING_PUBLIC_KEY-$DEFAULT_SIGNING_PUBLIC_KEY}"
  if [[ -z "$signing_pubkey" ]]; then
    echo "error: CHAOS_SIGNING_PUBLIC_KEY is required for signature verification" >&2
    echo "  Unset it to use the key built into this script, or set it to your own." >&2
    exit 1
  fi
  # OpenSSL first: a base OS component, so a default install needs no extra
  # runtime. python3+cryptography stays the fallback for openssl builds that
  # cannot do Ed25519 (LibreSSL among them).
  if command -v openssl >/dev/null 2>&1 && openssl_ed25519_usable; then
    SIGNATURE_BACKEND=openssl
  elif command -v python3 >/dev/null 2>&1 && python3 -c "from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey" >/dev/null 2>&1; then
    SIGNATURE_BACKEND=python
  else
    echo "error: signature verification needs an openssl with Ed25519 support," >&2
    echo "  or python3 with the 'cryptography' package (Debian/Ubuntu:" >&2
    echo "  apt-get install -y openssl, or apt-get install -y python3-cryptography)." >&2
    echo "  To bypass (NOT recommended), set CHAOS_SKIP_SIGNATURE=1." >&2
    exit 1
  fi
  # The key must decode to exactly one Ed25519 public key (32 raw bytes); the
  # same rule install.ps1 enforces. Checked here so a malformed key fails with
  # a clear reason instead of as a signature failure after a full download.
  local key_len=""
  if [[ "$SIGNATURE_BACKEND" == "openssl" ]]; then
    key_len="$(printf '%s' "$signing_pubkey" | tr -d '[:space:]' | openssl base64 -d -A 2>/dev/null | wc -c | tr -d '[:space:]' || true)"
  else
    key_len="$(python3 -c 'import base64, sys; print(len(base64.b64decode(sys.argv[1])))' "$signing_pubkey" 2>/dev/null || echo 0)"
  fi
  if [[ "$key_len" != "32" ]]; then
    echo "error: CHAOS_SIGNING_PUBLIC_KEY is not a valid Ed25519 public key (expected 32 raw bytes)" >&2
    exit 1
  fi
}
require_signature_prerequisites

echo "downloading..."
# Large binary: short connect timeout for failover; no overall max-time once
# the transfer is moving (140MB+ assets).
USED_URL="$(download_github "$ORIGIN_URL" "$TMP" 12 0 1048576)" || exit 1
echo "  from: ${USED_URL}"

# Integrity: verify against the release's published SHA256SUMS BEFORE the binary
# is ever made executable or run. Set CHAOS_SKIP_CHECKSUM=1 only if you have
# verified the download some other way.
verify_checksum() {
  if [[ "${CHAOS_SKIP_CHECKSUM:-0}" == "1" ]]; then
    echo "warning: checksum verification skipped (CHAOS_SKIP_CHECKSUM=1)" >&2
    return 0
  fi

  local sums expected actual sums_tmp
  sums_tmp="$(mktemp)"
  if ! download_github "$SUMS_ORIGIN" "$sums_tmp" 10 30 >/dev/null; then
    rm -f "$sums_tmp"
    echo "error: could not fetch SHA256SUMS for v${VERSION}." >&2
    echo "  This release may predate checksum publishing. To install anyway," >&2
    echo "  re-run with CHAOS_SKIP_CHECKSUM=1 (you are then trusting the download)." >&2
    exit 1
  fi
  sums="$(cat "$sums_tmp")"
  rm -f "$sums_tmp"

  expected="$(printf '%s\n' "$sums" | awk -v f="$ASSET" '$2 == f || $2 == "*" f {print $1; exit}')"
  if [[ -z "$expected" ]]; then
    echo "error: SHA256SUMS has no entry for ${ASSET}" >&2
    exit 1
  fi

  actual="$(sha256_of "$TMP")" || {
    echo "error: no sha256sum/shasum available to verify the download" >&2
    echo "  install coreutils, or re-run with CHAOS_SKIP_CHECKSUM=1" >&2
    exit 1
  }

  if [[ "$actual" != "$expected" ]]; then
    echo "error: checksum mismatch for ${ASSET}" >&2
    echo "  expected: ${expected}" >&2
    echo "  actual:   ${actual}" >&2
    echo "  Refusing to install. This download may be corrupt or tampered with." >&2
    exit 1
  fi
  echo "checksum OK (${actual})"
}
verify_checksum

# Signature verification is mandatory unless the user explicitly sets
# CHAOS_SKIP_SIGNATURE=1. Missing sidecars, public keys, or verification
# prerequisites fail closed instead of silently downgrading to checksums.
verify_signature() {
  if [[ "${CHAOS_SKIP_SIGNATURE:-0}" == "1" ]]; then
    echo "warning: signature verification skipped (CHAOS_SKIP_SIGNATURE=1)" >&2
    return 0
  fi

  local sig_tmp
  sig_tmp="$(mktemp)"
  if ! download_github "$SIG_ORIGIN" "$sig_tmp" 10 30 >/dev/null 2>&1; then
    rm -f "$sig_tmp"
    echo "error: required signature sidecar unavailable for ${ASSET}" >&2
    exit 1
  fi

  # The key, the backend and the key-shape check were settled before the
  # download by require_signature_prerequisites; $signing_pubkey and
  # $SIGNATURE_BACKEND are that decision.
  local ok=0
  if [[ "$SIGNATURE_BACKEND" == "openssl" ]]; then
    if openssl_ed25519_verify "$signing_pubkey" "$TMP" "$sig_tmp"; then
      ok=1
    fi
  elif [[ "$SIGNATURE_BACKEND" == "python" ]]; then
    # python fallback: Ed25519 via the cryptography package (raw -- no pre-hash).
    if python3 -c "
import base64

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

pk = Ed25519PublicKey.from_public_bytes(base64.b64decode('$signing_pubkey'))

with open('$sig_tmp', 'r') as f:
    sig = base64.b64decode(f.read().strip())
with open('$TMP', 'rb') as f:
    data = f.read()

pk.verify(sig, data)
" 2>/dev/null; then
      ok=1
    fi
  fi
  rm -f "$sig_tmp"
  if [[ "$ok" -ne 1 ]]; then
    echo "error: signature verification FAILED for ${ASSET}" >&2
    echo "  The binary may have been tampered with. Refusing to install." >&2
    echo "  To bypass (NOT recommended), set CHAOS_SKIP_SIGNATURE=1." >&2
    exit 1
  fi
  if [[ "$SIGNATURE_BACKEND" == "openssl" ]]; then
    echo "signature OK (openssl)"
  else
    echo "signature OK (python3 cryptography)"
  fi
}
verify_signature

chmod +x "$TMP"
# Smoke before replace
if ! "$TMP" --version >/dev/null 2>&1; then
  # Some builds may need a tty for full UI; --version should still work.
  if ! "$TMP" --help >/dev/null 2>&1; then
    echo "warning: binary did not respond to --version/--help; installing anyway" >&2
  fi
fi

# Publish into downloads/ under the versioned name auto-update expects, then
# point bin/{chaos,agent} at it via relative symlinks. Relative targets survive
# Docker bind-mounts that remap $HOME (same rationale as chaos update).
mv -f "$TMP" "$STORED_PATH"
chmod +x "$STORED_PATH"
trap - EXIT

REL_TARGET="../downloads/${STORED_NAME}"
atomic_symlink "$REL_TARGET" "$DEST"
atomic_symlink "$REL_TARGET" "$AGENT_DEST"
atomic_symlink "${STORED_NAME}" "${DOWNLOAD_DIR}/chaos-latest"

echo "installed: $DEST -> ${REL_TARGET}"
if "$DEST" --version 2>/dev/null; then
  :
else
  echo "(binary installed; --version unavailable in this environment)"
fi

if [[ "$MODIFY_PATH" -eq 1 ]]; then
  configure_path "$INSTALL_DIR"
fi

echo
echo "OK. Verify (this session may need PATH first — curl|bash does not update the parent shell):"
echo "  export PATH=\"${INSTALL_DIR}:\$PATH\""
echo "  chaos --version"
echo "Or use the full path: ${DEST} --version"
echo "New terminals pick up PATH from your shell rc automatically."
