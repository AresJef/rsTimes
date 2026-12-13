"""Render installed namespace declarations at their actual public paths."""
import json
from pathlib import Path
from sphinx.ext.napoleon import Config
from sphinx.ext.napoleon.docstring import NumpyDocstring


def render(snapshot: Path, destination: Path) -> None:
    data = json.loads(snapshot.read_text())
    config = Config(napoleon_preprocess_types=True, napoleon_type_aliases={
        'date': 'datetime.date', 'datetime': 'datetime.datetime',
        'time': 'datetime.time', 'timedelta': 'datetime.timedelta',
    })
    for namespace in data['namespaces']:
        root = namespace['path']
        series = root == 'polars.Series.pldt'
        title = 'Polars Series date namespace' if series else 'Polars expression date namespace'
        lines = [title, '=' * len(title), '',
                 f'.. py:class:: {root}', '',
                 '   Access this namespace on a real Polars Series.' if series else '   Access this namespace on a native Polars Expr. Results execute in select or collect.', '',
                 '   Import ``rstimes.pldt`` or load ``Pldt`` to register the accessor.', '',
                 'See the :doc:`../guides/pldt` guide for native storage and the',
                 ':doc:`../guides/expressions` guide for executed eager and lazy queries.', '']
        seen = {}
        for member in namespace['members']:
            name = member['name']
            if name in seen:
                if member["property"] or seen[name]:
                    raise ValueError(f"Conflicting namespace roles for {root}.{name}")
                lines += [f".. py:method:: {root}.{member['signature']}", "   :no-index:", ""]
                continue
            seen[name] = member["property"]
            if member['property']:
                lines += [f'.. py:property:: {root}.{name}', '']
            else:
                lines += [f".. py:method:: {root}.{member['signature']}", '']
            rendered = str(NumpyDocstring(member['docstring'], config)).splitlines()
            lines += ['   ' + line if line else '' for line in rendered] + ['']
        filename = 'polars-series.rst' if series else 'polars-expressions.rst'
        (destination / filename).write_text('\n'.join(lines) + '\n')
