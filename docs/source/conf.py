# Configuration file for the Sphinx documentation builder.
#
# For the full list of built-in configuration values, see the documentation:
# https://www.sphinx-doc.org/en/master/usage/configuration.html

import os
import sys

import sphinx_github_changelog
import sphinx_github_changelog.changelog

sys.path.insert(0, os.path.abspath("../../src"))
sys.path.insert(0, os.path.abspath("."))

import bedrock_server_manager  # noqa: E402

# -- Project information -----------------------------------------------------
# https://www.sphinx-doc.org/en/master/usage/configuration.html#project-information

project = "Bedrock Server Manager"
copyright = "2026, DMedina559"
author = "DMedina559"
release = bedrock_server_manager.__version__
version = release

# -- General configuration ---------------------------------------------------
# https://www.sphinx-doc.org/en/master/usage/configuration.html#general-configuration

extensions = [
    "sphinx_click",
    "sphinx.ext.autodoc",
    "myst_parser",
    "sphinx_github_changelog",
]

# Sphinx 9's dynamic autodoc can encounter import-order-dependent Pydantic
# schema errors. Keep the class-based reader used by Sphinx 8.
autodoc_use_legacy_class_based = True

myst_heading_anchors = 3

templates_path = ["../sphinx_build/_templates"]
exclude_patterns = ["_build", "Thumbs.db", ".DS_Store"]


# -- Options for HTML output -------------------------------------------------
# https://www.sphinx-doc.org/en/master/usage/configuration.html#options-for-html-output

html_theme = "sphinx_rtd_theme"
html_static_path = ["../sphinx_build/_static"]
html_favicon = "../sphinx_build/_static/favicon.ico"
html_logo = "../sphinx_build/_static/favicon-96x96.png"
html_css_files = [
    "css/bsm/tokens.css",
    "css/bsm/default.css",
    "css/bsm/density.css",
    "css/custom_sphinx_styles.css",
]
html_js_files = ["js/custom_docs.js"]

html_theme_options = {
    "logo_only": False,
    "prev_next_buttons_location": "bottom",
    "style_external_links": True,
    "collapse_navigation": False,
    "sticky_navigation": True,
    "navigation_depth": 4,
    "includehidden": True,
    "titles_only": False,
}

sphinx_github_changelog_token = os.environ.get(
    "SPHINX_GITHUB_CHANGELOG_TOKEN"
) or os.environ.get("GITHUB_TOKEN")

# MonkeyPatch sphinx_github_changelog to ignore pre-releases
original_node_for_release = sphinx_github_changelog.changelog.node_for_release


def node_for_release_ignore_prerelease(release, pypi_name=None):
    is_pre = False
    if isinstance(release, dict):
        is_pre = release.get("isPrerelease", False) or release.get("prerelease", False)
    else:
        is_pre = getattr(release, "is_prerelease", False)

    if is_pre:
        return None
    return original_node_for_release(release, pypi_name)


sphinx_github_changelog.changelog.node_for_release = node_for_release_ignore_prerelease
