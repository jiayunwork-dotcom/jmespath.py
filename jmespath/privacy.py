"""Privacy protection for JMESPath queries.

The guard in this module tracks the mapping objects that came from the
original query input.  Query-created mappings (for example those produced by a
multi-select hash) and expression literals are therefore not treated as input
objects even when they use one of the configured private field names.
"""

from collections.abc import Mapping, Sequence


_DENIED_MESSAGE = "access to a protected private field is not permitted"

# Built-in functions that only expose metadata about their input.  They are
# allowed to receive containers which themselves contain private entries.
_METADATA_FUNCTIONS = frozenset(("length", "type", "keys"))

# Higher-order functions which intentionally accept an array containing
# private entries.  Privacy is enforced while evaluating their expression
# references against individual elements.
_HIGHER_ORDER_FUNCTIONS = frozenset(
    ("map", "sort_by", "min_by", "max_by")
)


class PrivateFieldGuard(object):
    """Check values and accesses against a fixed private field name list."""

    def __init__(self, private_fields):
        if private_fields is None:
            self._private_fields = frozenset()
        else:
            self._private_fields = frozenset(private_fields)
        # ids() of every mapping reachable from the original query input.
        # The input and all values referenced by a query remain alive for the
        # duration of one search, so id() is safe to use as an identity key.
        self._source_mappings = set()

    @property
    def enabled(self):
        return bool(self._private_fields)

    def prepare(self, root):
        """Index the mapping objects in one query's input tree."""
        if not self.enabled:
            return

        seen = set()
        stack = [root]
        while stack:
            value = stack.pop()
            value_id = id(value)
            if value_id in seen:
                continue
            seen.add(value_id)

            if isinstance(value, Mapping):
                self._source_mappings.add(value_id)
                stack.extend(value.values())
            elif self._is_sequence(value):
                stack.extend(value)

    def check_field_access(self, value, field_name):
        """Reject a direct read of a private key in an input mapping."""
        if not self.enabled:
            return
        if (isinstance(field_name, str) and
                field_name in self._private_fields and
                self._is_source_mapping(value)):
            raise PermissionError(_DENIED_MESSAGE)

    def check_direct_entries(self, value):
        """Check the direct entries enumerated by an object value operation.

        This is used for ``object.*`` value projections and the
        ``values()`` built-in.  It checks only the entries directly present in
        the object being enumerated; nested containers are checked by the
        ordinary boundary scans where applicable.
        """
        if not self.enabled or not self._is_source_mapping(value):
            return
        for key in value:
            if isinstance(key, str) and key in self._private_fields:
                raise PermissionError(_DENIED_MESSAGE)

    def assert_public(self, value):
        """Reject a value tree containing any private input entry."""
        if not self.enabled:
            return

        seen = set()
        stack = [value]
        while stack:
            current = stack.pop()
            current_id = id(current)
            if current_id in seen:
                continue
            seen.add(current_id)

            if isinstance(current, Mapping):
                if current_id in self._source_mappings:
                    for key in current:
                        if isinstance(key, str) and key in self._private_fields:
                            raise PermissionError(_DENIED_MESSAGE)
                stack.extend(current.values())
            elif self._is_sequence(current):
                stack.extend(current)

    def check_function_arguments(self, function_name, arguments):
        """Apply the function-specific privacy policy to resolved args."""
        if not self.enabled:
            return

        if function_name in _METADATA_FUNCTIONS:
            return

        if function_name in _HIGHER_ORDER_FUNCTIONS:
            # Their array argument is explicitly allowed to contain private
            # entries.  Expref arguments are not data trees and are evaluated
            # through the normal visitor checks.
            return

        if function_name == "values":
            if arguments:
                self.check_direct_entries(arguments[0])
            return

        for argument in arguments:
            self.assert_public(argument)

    def _is_source_mapping(self, value):
        return (isinstance(value, Mapping) and
                id(value) in self._source_mappings)

    @staticmethod
    def _is_sequence(value):
        return isinstance(value, Sequence) and not isinstance(
            value, (str, bytes, bytearray))
