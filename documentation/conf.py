"""Static English documentation; never imports a source-checkout product."""
import json
import runpy
from pathlib import Path

HERE = Path(__file__).resolve().parent
TARGET = json.loads((HERE / "target.json").read_text())
runpy.run_path(str(HERE / '_tools/render_namespaces.py'))['render'](
    HERE / '_stubs/rstimes/namespaces.json', HERE / 'api')
runpy.run_path(str(HERE / "_tools/render_host_index.py"))["render"](HERE)
project = "rsTimes"
author = "rsTimes contributors"
copyright = "2026, rsTimes contributors"
language = "en"
version = release = TARGET["version"]
extensions = ["sphinx_design", "myst_parser", "autoapi.extension", "sphinx.ext.napoleon", "sphinx.ext.doctest", "sphinx_copybutton"]
source_suffix = {".md": "markdown", ".rst": "restructuredtext"}
exclude_patterns = ["_build", "_checks", "_migration", "_stubs", "_tools", "_data", "**/.DS_Store"]
myst_enable_extensions = ["colon_fence", "deflist", "fieldlist"]
myst_heading_anchors = 5
html_theme = "pydata_sphinx_theme"
html_title = f"rsTimes {release} documentation"
html_baseurl = f"https://aresjef.github.io/rsTimes/{release}/"
html_static_path = ["_static"]
html_css_files = ["rstimes.css"]
html_js_files = ["rstimes-docs.js"]
html_favicon = '_static/favicon.svg'
html_theme_options = {
    "logo": {"text": "rsTimes"},
    # pydata-sphinx-theme 0.24.0 avoids 1-item dropdowns; keep 6 reader links in desktop top nav and link Development in footer.
    "header_links_before_dropdown": 7,
    "navbar_end": ["theme-switcher", "navbar-icon-links"],
    "navbar_persistent": ["search-button"],
    "github_url": "https://github.com/AresJef/rsTimes",
    "navigation_with_keys": False,
    "show_toc_level": 2,
    "navigation_depth": 3,
    "footer_start": ["copyright"],
    "footer_center": ["development-link"],
    "footer_end": ["sphinx-version"],
}
html_context = {"default_mode": "auto"}
html_show_sourcelink = False
html_copy_source = False
templates_path = ['_templates']
html_theme_options['navbar_end'].insert(0, 'version-link')
autoapi_type = "python"
autoapi_dirs = [str(HERE / "_stubs")]
autoapi_file_patterns = ["*.pyi"]
autoapi_root = "api/reference"
autoapi_options = ["members", "show-module-summary", "special-members"]
autoapi_add_toctree_entry = False
autoapi_keep_files = False
autoapi_python_class_content = "class"
autoapi_member_order = "bysource"
autoapi_python_use_implicit_namespaces = False
napoleon_numpy_docstring = True
napoleon_google_docstring = False
napoleon_preprocess_types = True
napoleon_type_aliases = {"date": "datetime.date", "datetime": "datetime.datetime", "time": "datetime.time", "timedelta": "datetime.timedelta"}
copybutton_selector = 'div[class^="highlight-"]:not(.highlight-text):not(.highlight-none) pre'
doctest_default_flags = 0


def skip_private(app, what, name, obj, skip, options):
    if any(part.startswith("_") and not (part.startswith("__") and part.endswith("__")) for part in name.split(".")):
        return True
    if name.rsplit('.', 1)[-1] in ('__new__', '__init__'):
        # AutoAPI otherwise hides constructor methods, including the actual
        # immutable-class signature declared in __new__.
        return False
    return skip



# Built-in type references must not resolve by suffix to namespace accessors
# such as Pddt.str/Pldt.str or Pldt.list. Fully-qualified public API references
# are left untouched. No warning categories are suppressed.
BUILTIN_TYPES = frozenset(('str', 'bytes', 'bytearray', 'bool', 'int', 'float', 'complex', 'list', 'tuple', 'dict', 'set', 'frozenset', 'object', 'type', 'memoryview', 'range', 'slice'))


def qualify_builtin_types(app, doctree):
    from sphinx import addnodes

    for node in doctree.findall(addnodes.pending_xref):
        if node.get('refdomain') == 'py' and node.get('reftype') in ('class', 'obj') and node.get('reftarget') in BUILTIN_TYPES:
            node['reftarget'] = 'builtins.' + node['reftarget']


def setup(app):
    app.connect("autoapi-skip-member", skip_private)
    app.connect("doctree-read", qualify_builtin_types)
    examples = runpy.run_path(str(HERE / '_tools/link_examples.py'))
    app.connect('builder-inited', examples['load_links'])
    app.connect('doctree-read', examples['link_examples'])
    public_types = runpy.run_path(str(HERE / '_tools/public_types.py'))
    app.connect('doctree-read', public_types['link_types'])
    integrity = runpy.run_path(str(HERE / '_tools/build_integrity.py'))
    app.connect('builder-inited', integrity['build_started'], priority=900)
    app.connect('build-finished', integrity['build_finished'], priority=900)
