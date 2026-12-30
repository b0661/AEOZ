"""Tree of AEOZdash: nested nodes that open and close without JavaScript.

A node is a native ``<details>`` with its label in the ``<summary>``, both from
``components/html.py`` (ADR 0025), so the browser opens and closes it; a leaf holds content, e.g.
a form. The children of a node are indented along a guide line. MonsterUI has no tree: its
``Accordion`` and ``NavParentLi`` are menus driven by UIkit's JavaScript, which an htmx swap of
the tree would have to start again.

The styles are the ``aeozdash-tree`` rules in ``AEOZDASH_STYLES`` (``components/theme.py``): they
take the border and padding of MonsterUI's ``Details`` and ``Summary`` off and turn the chevron of
an open node, of each node on its own (Tailwind's ``group-open`` would also turn the chevrons of
the closed nodes inside an open one).
"""

from collections.abc import Sequence
from typing import Any

from aeoz.applications.aeozdash.components.html import (
    FT,
    Details,
    Div,
    Span,
    Summary,
    UkIcon,
)

#: Class of the tree; its styles select the nodes and leaves below it.
TREE_CLASS = "aeozdash-tree"


def Tree(*nodes: Any, **kwargs: Any) -> FT:
    """A tree of nodes and leaves.

    Args:
        *nodes: The top nodes and leaves (``TreeNode``, ``TreeLeaf``).
        **kwargs: Further attributes of the tree's ``div``, e.g. ``id``.

    Returns:
        The tree.
    """
    return Div(*nodes, cls=f"{TREE_CLASS} space-y-1", **kwargs)


def TreeNode(
    label: Any, *children: Any, open: bool = True, badges: Sequence[Any] = (), **kwargs: Any
) -> FT:
    """A node that opens and closes, with its children below it.

    Args:
        label: Text or tags of the node's line.
        *children: Nodes and leaves below the node.
        open: Whether the node is open when shown.
        badges: Tags shown after the label, e.g. ``Badge`` of ``widgets``.
        **kwargs: Further attributes of the ``details``, e.g. ``id`` or ``data_*``.

    Returns:
        The node, a ``details`` element.
    """
    return Details(
        Summary(
            UkIcon("chevron-right", cls="aeozdash-tree-chevron shrink-0"),
            Span(label, cls="font-medium"),
            *badges,
            cls="aeozdash-tree-label flex flex-wrap items-center gap-2",
        ),
        Div(*children, cls="aeozdash-tree-children space-y-1"),
        open=open,
        cls="aeozdash-tree-node",
        **kwargs,
    )


def TreeLeaf(*content: Any, **kwargs: Any) -> FT:
    """A leaf of the tree: content without children, e.g. a found device with its form.

    Args:
        *content: Tags of the leaf.
        **kwargs: Further attributes of the leaf's ``div``.

    Returns:
        The leaf.
    """
    return Div(*content, cls="aeozdash-tree-leaf space-y-2", **kwargs)
