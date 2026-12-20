//! Installs owned by WinGet, detected from the running executable's path.
//!
//! Nothing writes, renames, or deletes a file in a WinGet package dir: WinGet re-checks the package exe's hash and
//! refuses `upgrade`/`uninstall` without `--force` once it changes.
//! Detection reads only `current_exe()`, raw or canonical: no PATH scan, registry, PowerShell, `winget.exe`, network,
//! or cache.
//! The matcher is pure and cfg-agnostic so Linux CI covers it. It matches the package directory, never the exe file
//! name, which WinGet may keep as the downloaded file name.

use std::path::Path;

use crate::version::is_stable_channel;

pub(crate) const WINGET: &str = "winget";
pub(crate) const UPGRADE_COMMAND: &str = "winget upgrade --id xAI.GrokBuild -e";
const INSTALL_COMMAND: &str = "winget install --id xAI.GrokBuild -e";

/// WinGet names a portable package dir `<PackageIdentifier>_<SourceIdentifier>`.
const PACKAGE_DIR_PREFIX: &str = "xAI.GrokBuild_";

/// True iff three consecutive segments of `path` (split on '/' and '\', ASCII case-folded) are `WinGet`, `Packages`,
/// and `xAI.GrokBuild_<source>` with a non-empty source.
pub(crate) fn is_winget_package_path(path: &Path) -> bool {
    let path = path.to_string_lossy();
    let segments: Vec<&str> = path.split(['/', '\\']).collect();
    segments.windows(3).any(|window| match window {
        [winget, packages, package] => {
            winget.eq_ignore_ascii_case("WinGet")
                && packages.eq_ignore_ascii_case("Packages")
                && package
                    .split_at_checked(PACKAGE_DIR_PREFIX.len())
                    .is_some_and(|(prefix, source)| {
                        prefix.eq_ignore_ascii_case(PACKAGE_DIR_PREFIX) && !source.is_empty()
                    })
        }
        _ => false,
    })
}

/// The release a printed WinGet command installs.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Target<'a> {
    /// The newest release WinGet has.
    Newest,
    /// The newest release, reinstalled even when it is already installed.
    Reinstall,
    /// One release: a `--version` pin, or the newest release an org version cap allows.
    Exact(&'a str),
}

impl Target<'_> {
    fn command(self) -> String {
        // `upgrade` refuses an older or equal version; `install --force` pins in either direction.
        match self {
            Target::Newest => UPGRADE_COMMAND.to_owned(),
            Target::Reinstall => format!("{INSTALL_COMMAND} --force"),
            Target::Exact(version) => format!("{INSTALL_COMMAND} --version {version} --force"),
        }
    }
}

/// What `chaos update` prints for a WinGet install. `channel` is the requested or configured channel, which WinGet
/// cannot honor unless it is stable.
pub(crate) fn hand_off_message(target: Target<'_>, channel: &str) -> String {
    let command = target.command();
    let channel_note = ignored_channel_note(channel);
    format!(
        "Chaos 是通过 WinGet 安装的，更新由 WinGet 管理。\n\
         {channel_note}\
         请退出所有正在运行的 Chaos 会话（`chaos leader kill` 可停止后台 leader），然后运行：\n  \
         {command}\n\
         如果 WinGet 是为所有用户安装的，请使用管理员终端。\n\
         新版本可能需要几天才会进入 WinGet。\
         如果 WinGet 还没有列出该版本，请稍后再试。\n"
    )
}

/// Why a requested or configured `channel` has no effect on a WinGet install; empty when it is stable.
pub(crate) fn ignored_channel_note(channel: &str) -> String {
    if is_stable_channel(channel) {
        String::new()
    } else {
        format!("WinGet 只发布 stable 通道，因此 {channel} 通道对本次安装不生效。\n")
    }
}

/// Follows the new-version banner in headless runs and `chaos update --check`.
pub(crate) fn update_available_note(target: Target<'_>) -> String {
    format!(
        "已通过 WinGet 安装：退出 Chaos 并运行 `{}`\
         （新版本可能需要几天才会进入 WinGet）。",
        target.command()
    )
}

#[cfg(test)]
#[path = "winget_tests.rs"]
mod tests;
