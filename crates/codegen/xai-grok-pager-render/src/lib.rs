#![deny(clippy::indexing_slicing)]

pub mod appearance;
pub mod clipboard;
pub mod glyphs;
pub mod host;
pub mod input;
pub mod link_opener;
mod location_path;
pub mod modal_window_state;
pub mod prompt_images;
pub mod render;
pub mod search;
pub mod syntax;
pub mod terminal;
#[cfg(any(test, feature = "test-support"))]
pub mod test_text;
pub mod theme;
pub mod util;
