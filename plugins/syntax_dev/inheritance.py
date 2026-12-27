"""Look up definitions of syntaxes, which are extended via `extends`."""

import logging
from collections import namedtuple
from functools import lru_cache

import sublime
import yaml

__all__ = ('inherited_syntaxes',)

logger = logging.getLogger(__name__)

# `contexts`, `variables` and `branch_points` are tuples of `(name, line number)`
Syntax = namedtuple('Syntax', ['extends', 'contexts', 'variables', 'branch_points'])

Loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)


def inherited_syntaxes(extends, folder):
    """Collect all syntaxes, which are directly or indirectly extended.

    Args:
        extends (list): Values of the `extends` key of a syntax definition.
        folder (str): Resource path of the folder containing that syntax,
            used to resolve file names. May be empty.

    Returns:
        list: `(resource_path, Syntax)` tuples in order of precedence,
            which means a syntax precedes all syntaxes it extends
            and later entries of an `extends` list precede earlier ones.
    """
    result = []
    visited = set()

    def visit(name, folder):
        path = name if name.startswith("Packages/") else f"{folder}/{name}"
        if path in visited:
            return
        visited.add(path)

        try:
            syntax = _parse_syntax(sublime.load_resource(path))
        except (OSError, UnicodeError, yaml.YAMLError) as e:
            logger.debug("Unable to load extended syntax '%s': %s", path, e)
            return

        for base in syntax.extends:
            visit(base, path.rpartition("/")[0])
        result.append((path, syntax))

    for name in extends:
        visit(name, folder)

    result.reverse()
    return result


# Cached by content, so modified syntax definitions are parsed again.
@lru_cache(maxsize=32)
def _parse_syntax(text):
    root = _mapping(yaml.compose(text, Loader=Loader))

    extends = root.get('extends')
    if isinstance(extends, yaml.SequenceNode):
        bases = extends.value
    else:
        bases = [extends]

    contexts = _mapping(root.get('contexts'))

    return Syntax(
        extends=tuple(node.value for node in bases if isinstance(node, yaml.ScalarNode)),
        contexts=tuple(_definitions(root.get('contexts'))),
        variables=tuple(_definitions(root.get('variables'))),
        branch_points=tuple(_branch_points(contexts.values())),
    )


def _mapping(node):
    if not isinstance(node, yaml.MappingNode):
        return {}
    return {key.value: value for key, value in node.value if isinstance(key, yaml.ScalarNode)}


def _definition(node):
    return (node.value, node.start_mark.line + 1)


def _definitions(node):
    if isinstance(node, yaml.MappingNode):
        for key, _ in node.value:
            if isinstance(key, yaml.ScalarNode):
                yield _definition(key)


def _branch_points(nodes):
    stack = list(nodes)[::-1]
    visited = set()  # aliases may refer to a node multiple times
    while stack:
        node = stack.pop()
        if node in visited:
            continue
        visited.add(node)

        if isinstance(node, yaml.SequenceNode):
            stack.extend(reversed(node.value))
        elif isinstance(node, yaml.MappingNode):
            for key, value in reversed(node.value):
                if key.value == 'branch_point' and isinstance(value, yaml.ScalarNode):
                    yield _definition(value)
                else:
                    stack.append(value)
