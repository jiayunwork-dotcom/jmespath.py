"""Structural equality for JMESPath comparison operations.

The equality semantics implemented here follow the JSON value model rather
than Python's ``==`` operator:

* Booleans only equal the same boolean.
* Numbers compare by numeric value, but never equal booleans.
* Strings compare by content.
* ``None`` only equals ``None``.
* Values of different JSON categories are never equal.
* Arrays compare element by element, in order.
* Objects compare by pairing values that share the same string key; key
  order is irrelevant.

The comparison is fully iterative so it can traverse input trees deeper than
the Python recursion limit.  Repeated references to the same sub-object are
visited only once per comparison, and any reachable circular reference raises
:class:`ValueError`.
"""

from jmespath.compat import string_type


# JSON category tags.
_BOOLEAN = 'boolean'
_NUMBER = 'number'
_STRING = 'string'
_NULL = 'null'
_ARRAY = 'array'
_OBJECT = 'object'
_UNKNOWN = 'unknown'

_CONTAINER_CATEGORIES = (_ARRAY, _OBJECT)

_CIRCULAR_REFERENCE_MESSAGE = (
    'Circular reference detected while comparing JMESPath values')


def _category(value):
    # bool must be checked before int because bool is a subclass of int.
    if isinstance(value, bool):
        return _BOOLEAN
    if isinstance(value, (int, float)):
        return _NUMBER
    if isinstance(value, string_type):
        return _STRING
    if value is None:
        return _NULL
    if isinstance(value, list):
        return _ARRAY
    if isinstance(value, dict):
        return _OBJECT
    return _UNKNOWN


def _scalar_equal(left, right, category):
    if category in (_BOOLEAN, _NULL):
        # Identity is the meaningful relation for these singleton values and
        # avoids relying on a boolean comparing equal to 0 or 1 as an int.
        return left is right
    # Numbers, strings and non JSON-native values (for example
    # decimal.Decimal) defer to Python's own value equality.
    return left == right


class _PairFrame(object):
    """A comparison of two values, possibly still open on the work stack."""

    __slots__ = ('key', 'left', 'right', 'ok')

    def __init__(self, left, right):
        self.key = (id(left), id(right))
        self.left = left
        self.right = right
        # Whether every pair comparison nested in this frame succeeded.
        self.ok = True


class _SoloFrame(object):
    """A one-sided traversal whose only job is cycle detection."""

    __slots__ = ('side', 'value', 'value_id')

    def __init__(self, side, value):
        self.side = side
        self.value = value
        self.value_id = id(value)


class _EndPair(object):
    """Marker pushed below a pair frame's child work."""

    __slots__ = ('frame',)

    def __init__(self, frame):
        self.frame = frame


class _EndSolo(object):
    """Marker pushed below a solo frame's child work."""

    __slots__ = ('side', 'value_id')

    def __init__(self, side, value_id):
        self.side = side
        self.value_id = value_id


def equals(left, right):
    """Return whether two JSON values are structurally equal.

    Both values are inspected completely: a circular reference reachable from
    either side raises :class:`ValueError`, even when the values could be
    proven unequal without visiting the cyclic branch.  The inputs are never
    mutated.
    """
    stack = [_PairFrame(left, right)]
    # pair key -> open _PairFrame while gray, or ('black', bool) once done.
    pair_state = {}
    # Separate gray/black coloring for the two sides of solo traversals.
    solo_colors = ({}, {})
    # Open pair frames, outermost first, for propagating child mismatches.
    open_pairs = []
    result = True

    def mark_unequal():
        # The enclosing pair (if any) and the overall comparison fail.
        if open_pairs:
            open_pairs[-1].ok = False

    while stack:
        frame = stack.pop()

        if isinstance(frame, _EndSolo):
            solo_colors[frame.side][frame.value_id] = 'black'
            continue

        if isinstance(frame, _EndPair):
            pair = frame.frame
            # End markers are pushed and popped in stack order.
            open_pairs.pop()
            if not pair.ok:
                result = False
            pair_state[pair.key] = ('black', pair.ok)
            continue

        if isinstance(frame, _SoloFrame):
            if not isinstance(frame.value, (list, dict)):
                continue
            colors = solo_colors[frame.side]
            color = colors.get(frame.value_id)
            if color == 'gray':
                raise ValueError(_CIRCULAR_REFERENCE_MESSAGE)
            if color == 'black':
                continue
            colors[frame.value_id] = 'gray'
            stack.append(_EndSolo(frame.side, frame.value_id))
            value = frame.value
            if isinstance(value, list):
                children = value
            else:
                children = value.values()
            for child in reversed(list(children)):
                stack.append(_SoloFrame(frame.side, child))
            continue

        # Pair frame.
        pair = frame
        cached = pair_state.get(pair.key)
        if cached is not None:
            if isinstance(cached, _PairFrame):
                # Re-entering a pair that is still open is a cycle.
                raise ValueError(_CIRCULAR_REFERENCE_MESSAGE)
            # Finished pair: reuse its structural comparison result.
            if not cached[1]:
                result = False
                mark_unequal()
            continue

        left = pair.left
        right = pair.right
        left_category = _category(left)
        right_category = _category(right)

        if left_category != right_category:
            # Unequal, but both sides must still be fully walked so that a
            # cyclic branch on either side is reported.
            result = False
            mark_unequal()
            pair_state[pair.key] = pair
            stack.append(_EndPair(pair))
            open_pairs.append(pair)
            if left_category in _CONTAINER_CATEGORIES:
                stack.append(_SoloFrame(0, left))
            if right_category in _CONTAINER_CATEGORIES:
                stack.append(_SoloFrame(1, right))
            continue

        category = left_category
        if category not in _CONTAINER_CATEGORIES:
            if not _scalar_equal(left, right, category):
                result = False
                mark_unequal()
            continue

        # Container pair: open the frame and schedule its child work.
        pair_state[pair.key] = pair
        stack.append(_EndPair(pair))
        open_pairs.append(pair)

        if category == _ARRAY:
            if len(left) != len(right):
                # Length mismatch proves inequality, but every element of
                # both arrays is still walked for cycle detection.
                pair.ok = False
                result = False
                for child in reversed(left):
                    stack.append(_SoloFrame(0, child))
                for child in reversed(right):
                    stack.append(_SoloFrame(1, child))
                continue
            for left_child, right_child in reversed(list(zip(left, right))):
                stack.append(_PairFrame(left_child, right_child))
            continue

        # Objects: pair the values of shared keys regardless of key order.
        # Values of keys present on only one side are walked for cycles.
        left_keys = set(left)
        right_keys = set(right)
        if left_keys != right_keys:
            pair.ok = False
            result = False
        for key in left_keys & right_keys:
            stack.append(_PairFrame(left[key], right[key]))
        for key in left_keys - right_keys:
            stack.append(_SoloFrame(0, left[key]))
        for key in right_keys - left_keys:
            stack.append(_SoloFrame(1, right[key]))

    return result


def array_contains(subject, search):
    """Return whether ``search`` equals an element of ``subject``.

    Elements are compared from left to right and the first equal element
    short-circuits the search.  Every candidate examined before a match, and
    every element of the array when no match is found, is fully inspected; a
    circular reference encountered along the way raises :class:`ValueError`.
    """
    for element in subject:
        if equals(element, search):
            return True
    return False
