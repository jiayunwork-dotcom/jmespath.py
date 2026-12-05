"""Regression tests for JSON-style equality and contains().

The comparisons must follow the JSON value model instead of Python's
``==`` quirks: booleans are not numbers, containers are compared
structurally, circular references raise ``ValueError`` and shared
sub-objects must not be traversed repeatedly.
"""
import copy
import threading
import time
import unittest

import jmespath
from jmespath import compare
from jmespath import functions
from jmespath.visitor import Options


class CountingList(list):
    """List that counts indexed access so traversal cost can be observed."""

    def __init__(self, iterable=()):
        super(CountingList, self).__init__(iterable)
        self.index_accesses = 0
        self.iterations = 0

    def __getitem__(self, index):
        self.index_accesses += 1
        return super(CountingList, self).__getitem__(index)

    def __iter__(self):
        self.iterations += 1
        return super(CountingList, self).__iter__()


class ReportedDefectRegressionTests(unittest.TestCase):
    """End-to-end coverage of the originally reported inconsistencies."""

    def test_scalar_and_nested_bool_number_equality_agree(self):
        # A bare 1 vs True used to differ from [1] vs [True] because the
        # bool/number special case was only applied at the top level.
        payloads = [
            ({'a': 1}, 'a == `true`', False),
            ({'a': [1]}, 'a == `[true]`', False),
            ({'a': {'k': 1}}, 'a == `{"k": true}`', False),
            ({'a': [1, {'k': [0]}]}, 'a == `[1, {"k": [false]}]`', False),
            ({'a': True}, 'a == `true`', True),
            ({'a': [True]}, 'a == `[true]`', True),
        ]
        for payload, expression, expected in payloads:
            with self.subTest(expression=expression):
                self.assertIs(
                    jmespath.search(expression, payload), expected)
                compiled = jmespath.compile(expression)
                self.assertIs(
                    compiled.search(payload), expected)

    def test_ne_is_the_negation_of_eq(self):
        for payload, expression in [
            ({'a': 1}, 'a == `true`'),
            ({'a': [1]}, 'a == `[true]`'),
            ({'a': {'k': 1}}, 'a == `{"k": true}`'),
        ]:
            self.assertIsNot(
                jmespath.search(expression, payload),
                jmespath.search(expression.replace('==', '!='), payload))

    def test_contains_matches_equality_rules_at_every_depth(self):
        payloads = [
            ({'a': [True, False]}, 'contains(a, `1`)', False),
            ({'a': [[1]]}, 'contains(a, `[true]`)', False),
            ({'a': [{'k': 1}]}, 'contains(a, `{"k": true}`)', False),
            ({'a': [1, True]}, 'contains(a, `true`)', True),
            ({'a': [[True]]}, 'contains(a, `[true]`)', True),
        ]
        for payload, expression, expected in payloads:
            with self.subTest(expression=expression):
                self.assertIs(
                    jmespath.search(expression, payload), expected)

    def test_no_options_switch_is_required(self):
        expression = 'a == b'
        payload = {'a': [1], 'b': [True]}
        # Default options, keyword options, compiled expression all behave
        # identically without any feature flag.
        self.assertIs(jmespath.search(expression, payload), False)
        self.assertIs(
            jmespath.search(expression, payload, options=Options()), False)
        self.assertIs(
            jmespath.compile(expression).search(payload), False)
        self.assertIs(
            jmespath.compile(expression).search(
                payload, options=Options()), False)


class ScalarEqualityTests(unittest.TestCase):
    def test_boolean_is_not_a_number(self):
        cases = [
            ({'a': 1, 'b': True}, False),
            ({'a': True, 'b': 1}, False),
            ({'a': 0, 'b': False}, False),
            ({'a': False, 'b': 0}, False),
            ({'a': 1, 'b': False}, False),
            ({'a': True, 'b': False}, False),
            ({'a': True, 'b': True}, True),
            ({'a': False, 'b': False}, True),
        ]
        for payload, expected in cases:
            with self.subTest(payload=payload):
                self.assertIs(
                    jmespath.search('a == b', payload), expected)
                self.assertIs(
                    jmespath.search('a != b', payload), not expected)

    def test_numbers_compare_by_numeric_value(self):
        self.assertIs(
            jmespath.search('a == b', {'a': 1, 'b': 1.0}), True)
        self.assertIs(
            jmespath.search('a == b', {'a': 1.5, 'b': 1.5}), True)
        self.assertIs(
            jmespath.search('a == b', {'a': 2, 'b': 3}), False)
        self.assertIs(
            jmespath.search('a != b', {'a': 2, 'b': 3}), True)

    def test_strings_compare_by_content(self):
        self.assertIs(
            jmespath.search('a == b', {'a': 'same', 'b': 'same'}), True)
        self.assertIs(
            jmespath.search('a == b', {'a': '1', 'b': 1}), False)
        self.assertIs(
            jmespath.search('a == b', {'a': '', 'b': False}), False)

    def test_null_only_equals_null(self):
        self.assertIs(
            jmespath.search('a == b', {'a': None, 'b': None}), True)
        for other in (0, False, '', [], {}):
            with self.subTest(other=other):
                self.assertIs(
                    jmespath.search('a == b', {'a': None, 'b': other}),
                    False)

    def test_cross_category_values_are_never_equal(self):
        values = [True, 1, 1.0, 'one', None, [1], {'a': 1}]
        for left in values:
            for right in values:
                # int and float share the JSON "number" category and are
                # compared numerically; every other category pair differs.
                numeric = (int, float)
                same_category = (
                    isinstance(left, bool) and isinstance(right, bool) or
                    isinstance(left, numeric) and not isinstance(left, bool)
                    and isinstance(right, numeric)
                    and not isinstance(right, bool) or
                    type(left) in (str, list, dict, type(None))
                    and type(left) == type(right))
                expected = same_category and left == right
                with self.subTest(left=left, right=right):
                    self.assertIs(
                        compare.equals(left, right), expected)


class StructuralEqualityTests(unittest.TestCase):
    def test_nested_bool_number_mismatch_inside_array(self):
        # The top level is an array/object comparison, where plain Python
        # equality used to hide the 1 vs True discrepancy.
        self.assertIs(
            jmespath.search('a == b', {'a': [1], 'b': [True]}), False)
        self.assertIs(
            jmespath.search('a == b', {'a': [0], 'b': [False]}), False)
        self.assertIs(
            jmespath.search('a == b',
                            {'a': [1, [True]], 'b': [1, [1]]}), False)
        self.assertIs(
            jmespath.search('a == b',
                            {'a': [1, [True]], 'b': [1, [True]]}), True)

    def test_nested_bool_number_mismatch_inside_object(self):
        self.assertIs(
            jmespath.search('a == b',
                            {'a': {'x': 1}, 'b': {'x': True}}), False)
        self.assertIs(
            jmespath.search('a == b',
                            {'a': {'x': [1]}, 'b': {'x': [True]}}), False)
        self.assertIs(
            jmespath.search('a == b',
                            {'a': {'x': {'y': 1}},
                             'b': {'x': {'y': True}}}), False)

    def test_arrays_are_positionally_compared(self):
        self.assertIs(
            compare.equals([1, 2, 3], [1, 2, 3]), True)
        self.assertIs(
            compare.equals([1, 2, 3], [3, 2, 1]), False)
        self.assertIs(
            compare.equals([1, 2], [1, 2, 3]), False)
        self.assertIs(compare.equals([], []), True)

    def test_object_key_order_is_irrelevant(self):
        left = {'a': 1, 'b': [1, 2], 'c': {'x': True}}
        right = {'c': {'x': True}, 'b': [1, 2], 'a': 1}
        self.assertIs(compare.equals(left, right), True)
        self.assertIs(
            jmespath.search('a == b', {'a': left, 'b': right}), True)

    def test_objects_differ_on_keys_and_values(self):
        self.assertIs(
            compare.equals({'a': 1}, {'a': 1, 'b': 2}), False)
        self.assertIs(
            compare.equals({'a': 1}, {'b': 1}), False)
        self.assertIs(compare.equals({}, {}), True)
        self.assertIs(compare.equals({}, []), False)

    def test_shared_subobject_is_compared_by_content(self):
        shared = {'k': [1, 2, {'x': True}]}
        left = {'a': shared, 'b': shared, 'c': shared}
        right = {'a': copy.deepcopy(shared),
                 'b': copy.deepcopy(shared),
                 'c': copy.deepcopy(shared)}
        self.assertIs(compare.equals(left, right), True)

        different = copy.deepcopy(right)
        different['c']['k'][2]['x'] = False
        self.assertIs(compare.equals(left, different), False)

    def test_literal_comparisons_through_search_and_compile(self):
        payload = {'items': [
            {'key': True}, {'key': False}, {'key': 0}, {'key': 1},
            {'key': [0]}, {'key': [1]}, {'key': {'bar': [0]}},
            {'key': None}, {'key': {'a': 2}},
        ]}
        expectations = [
            ("items[?key == `true`]", [{'key': True}]),
            ("items[?key == `1`]", [{'key': 1}]),
            ("items[?key == `[1]`]", [{'key': [1]}]),
            ("items[?key == `{\"bar\": [0]}`]",
             [{'key': {'bar': [0]}}]),
            ("items[?key == `null`]", [{'key': None}]),
            ("length(items[?key != `true`])", 8),
        ]
        for expression, expected in expectations:
            with self.subTest(expression=expression):
                self.assertEqual(
                    jmespath.search(expression, payload), expected)

        compiled = jmespath.compile('items[?key == `true`]')
        self.assertEqual(
            compiled.search(payload), [{'key': True}])
        # A compiled expression reused with different data stays isolated.
        self.assertEqual(
            compiled.search({'items': [{'key': 1}, {'key': True}]}),
            [{'key': True}])

    def test_filters_use_equality_rules(self):
        payload = {'rows': [
            {'v': 1}, {'v': True}, {'v': 0}, {'v': False},
            {'v': [1]}, {'v': [True]},
        ]}
        self.assertEqual(
            jmespath.search('rows[?v == `1`]', payload), [{'v': 1}])
        self.assertEqual(
            jmespath.search('rows[?v == `true`]', payload),
            [{'v': True}])
        self.assertEqual(
            jmespath.search('rows[?v == `[true]`]', payload),
            [{'v': [True]}])
        self.assertEqual(
            jmespath.search('rows[?v != `false`]', payload),
            [{'v': 1}, {'v': True}, {'v': 0},
             {'v': [1]}, {'v': [True]}])


class ContainsTests(unittest.TestCase):
    def test_array_contains_uses_structural_equality(self):
        cases = [
            ([True, False], 1, False),
            ([0, 1], True, False),
            ([0, 1], 1, True),
            ([True, False], True, True),
            ([[1], [2]], [True], False),
            ([{'a': 1}], {'a': True}, False),
            ([{'a': 1}], {'a': 1}, True),
            (['a', 'b', 'c'], 'b', True),
            ([None], None, True),
            ([None], 0, False),
            ([], 1, False),
        ]
        for subject, search, expected in cases:
            with self.subTest(subject=subject, search=search):
                self.assertIs(
                    compare.array_contains(subject, search), expected)

    def test_contains_builtin_for_arrays(self):
        self.assertIs(
            jmespath.search('contains(a, `1`)',
                            {'a': [True, False]}), False)
        self.assertIs(
            jmespath.search('contains(a, `true`)',
                            {'a': [0, 1]}), False)
        self.assertIs(
            jmespath.search('contains(a, `{"x": [1]}`)',
                            {'a': [{'x': [True]}]}), False)
        self.assertIs(
            jmespath.search('contains(a, `{"x": [1]}`)',
                            {'a': [{'x': [1]}]}), True)

    def test_contains_builtin_for_strings_is_unchanged(self):
        self.assertTrue(
            jmespath.search("contains('jmespath', 'mes')", {}))
        self.assertFalse(
            jmespath.search("contains('jmespath', 'xyz')", {}))
        # Numeric needles are simply not substrings; the type check still
        # rejects non string/array subjects exactly as before.
        from jmespath import exceptions
        with self.assertRaises(exceptions.JMESPathTypeError):
            jmespath.search('contains(`false`, `d`)', {})

    def test_contains_checks_candidates_left_to_right_and_short_circuits(self):
        calls = []

        class RecordingList(list):
            def __iter__(self):
                calls.append('iterated')
                return super(RecordingList, self).__iter__()

        subject = RecordingList([1, 2, 3])
        self.assertIs(compare.array_contains(subject, 2), True)
        self.assertEqual(calls, ['iterated'])

        # First match wins even if a later element is cyclic.
        cyclic = [1, 2]
        cyclic.append(cyclic)
        self.assertIs(compare.array_contains(cyclic, 2), True)
        # Without an early match the cyclic tail must be reported.
        with self.assertRaises(ValueError):
            compare.array_contains(cyclic, 'missing')

    def test_contains_inside_filter_expression(self):
        payload = {'rows': [
            {'tags': [1, 2]},
            {'tags': [True]},
            {'tags': [2, 3]},
        ]}
        self.assertEqual(
            jmespath.search('rows[?contains(tags, `1`)]', payload),
            [{'tags': [1, 2]}])


class CircularReferenceTests(unittest.TestCase):
    def assert_circular(self, left, right):
        with self.assertRaises(ValueError):
            compare.equals(left, right)

    def test_self_referential_object_is_rejected(self):
        cyclic = {}
        cyclic['self'] = cyclic
        self.assert_circular(cyclic, cyclic)
        self.assert_circular(cyclic, {})
        # A top level mismatch must not suppress the cycle check.
        self.assert_circular(cyclic, 1)
        self.assert_circular(1, cyclic)

    def test_self_referential_array_is_rejected(self):
        cyclic = []
        cyclic.append(cyclic)
        self.assert_circular(cyclic, [])
        self.assert_circular([], cyclic)
        self.assert_circular(cyclic, cyclic)

    def test_cycle_nested_in_otherwise_unequal_structure(self):
        cyclic = {'a': 1}
        cyclic['loop'] = [cyclic]
        # Different key sets and different array lengths would be enough to
        # decide inequality, yet the cyclic branch must still be inspected.
        self.assert_circular(cyclic, {'a': 1, 'other': 2})
        self.assert_circular([1, 2, cyclic], [1, 2])
        self.assert_circular({'x': [1, 2, cyclic]}, {'x': [1]})

    def test_cycle_behind_array_length_mismatch(self):
        # Wrap a base list in many single-element arrays, then close the
        # loop by pointing the base list back at the outer wrapper.
        base = [1, 2]
        node = base
        for _ in range(20):
            node = [node]
        base.append(node)
        # The top level differs in length, which alone proves inequality,
        # but the cyclic tail on the unequal side must still be reported.
        self.assert_circular(['different', 'length'], node)
        self.assert_circular(node, ['different', 'length'])

    def test_cycle_on_one_side_inside_shared_key_pair(self):
        cyclic = {'k': 1}
        cyclic['back'] = cyclic
        self.assert_circular({'a': cyclic}, {'a': {'k': 1}})
        self.assert_circular({'a': {'k': 1}}, {'a': cyclic})

    def test_cross_references_forming_a_cycle_are_rejected(self):
        left_a = {'name': 'a'}
        left_b = {'name': 'b'}
        left_a['peer'] = left_b
        left_b['peer'] = left_a
        right_a = {'name': 'a'}
        right_b = {'name': 'b'}
        right_a['peer'] = right_b
        right_b['peer'] = right_a
        # Same shape, same values, but structurally cyclic.
        self.assert_circular(left_a, right_a)

    def test_dag_references_are_not_cycles(self):
        leaf = {'v': 1}
        root = {'a': leaf, 'b': {'c': leaf}}
        mirror = copy.deepcopy(root)
        self.assertIs(compare.equals(root, mirror), True)
        self.assertIs(compare.equals(root, root), True)

    def test_circular_inputs_surface_through_search(self):
        cyclic = {}
        cyclic['self'] = cyclic
        with self.assertRaises(ValueError):
            jmespath.search('a == b', {'a': cyclic, 'b': {}})
        with self.assertRaises(ValueError):
            jmespath.search('a != b', {'a': cyclic, 'b': {}})
        with self.assertRaises(ValueError):
            jmespath.search('contains(a, `1`)', {'a': [cyclic]})

    def test_short_circuited_branches_are_not_inspected(self):
        # JMESPath && must not evaluate the cyclic right operand when the
        # left operand is false, so no ValueError is expected.
        cyclic = {}
        cyclic['self'] = cyclic
        self.assertIs(
            jmespath.search('`false` && (a == b)',
                            {'a': cyclic, 'b': cyclic}), False)
        self.assertIs(
            jmespath.search('`true` || (a == b)',
                            {'a': cyclic, 'b': cyclic}), True)


class DeepNestingAndSharedReferenceTests(unittest.TestCase):
    def _nested_objects(self, depth):
        value = {'leaf': True, 'count': 0}
        for level in range(depth):
            value = {'leaf': value, 'count': level + 1}
        return value

    def test_compares_1200_nested_objects_iteratively(self):
        depth = 1200
        left = self._nested_objects(depth)
        right = self._nested_objects(depth)
        self.assertIs(compare.equals(left, right), True)

        unequal = self._nested_objects(depth)
        unequal['leaf']['leaf']['leaf']['count'] = -1
        self.assertIs(compare.equals(left, unequal), False)

        # Also through the public API with both invocation styles.
        payload = {'a': left, 'b': right}
        self.assertTrue(
            jmespath.search('a == b', payload))
        compiled = jmespath.compile('a == b')
        self.assertTrue(compiled.search(payload))

    def _diamond_lists(self, levels):
        # Each level holds two references to the exact same next-level list.
        node = CountingList([0, 0])
        levels_built = [node]
        for _ in range(levels):
            node = CountingList([node, node])
            levels_built.append(node)
        return node, levels_built

    def test_48_level_diamond_lists_are_not_traversed_exponentially(self):
        levels = 48
        root, all_levels = self._diamond_lists(levels)
        mirror = copy.deepcopy(root)

        before = time.perf_counter()
        self.assertIs(compare.equals(root, mirror), True)
        elapsed = time.perf_counter() - before
        # A naive expansion would perform 2**48 comparisons; the linear walk
        # finishes essentially instantly.
        self.assertLess(elapsed, 5.0)

        # Every shared level is driven by a single pair frame, which zips
        # the two references together, so traversal work stays constant per
        # level (a length check and one iteration) instead of growing with
        # the 2**48 expanded reference count.
        for level in all_levels:
            self.assertLessEqual(level.iterations, 2)
            self.assertEqual(level.index_accesses, 0)

        unequal_mirror = copy.deepcopy(root)
        # Mutate a deeply shared leaf; inequality must still be detected.
        target = unequal_mirror
        for _ in range(levels):
            target = target[0]
        target[0] = 1
        self.assertIs(compare.equals(root, unequal_mirror), False)

    def test_deep_structure_through_contains(self):
        levels = 48
        root, _ = self._diamond_lists(levels)
        needle = copy.deepcopy(root)
        self.assertIs(compare.array_contains([1, needle, 2], root), True)
        self.assertIs(
            compare.array_contains([1, {'other': needle}], root), False)


class MutationAndConcurrencyTests(unittest.TestCase):
    def test_comparison_does_not_mutate_inputs(self):
        left = {'a': [1, 2, {'b': True}], 'c': None}
        right = {'a': [1, 2, {'b': False}]}
        left_snapshot = copy.deepcopy(left)
        right_snapshot = copy.deepcopy(right)
        compare.equals(left, right)
        compare.array_contains([left, right], left)
        self.assertEqual(left, left_snapshot)
        self.assertEqual(right, right_snapshot)

    def test_custom_function_mutations_are_visible_to_later_comparison(self):
        class FlipFunctions(functions.Functions):
            @functions.signature({'types': ['object']})
            def _func_flip_flag(self, arg):
                arg['flag'] = not arg['flag']
                return arg

        options = Options(custom_functions=FlipFunctions())
        payload = {'flag': False}
        # The custom function mutates the very same mapping the comparison
        # then reads, so the second comparison sees the new value.
        result = jmespath.search(
            'flip_flag(@).flag == `true`', payload, options=options)
        self.assertIs(result, True)
        self.assertEqual(payload, {'flag': True})

        result = jmespath.search(
            'flip_flag(@).flag == `false`', payload, options=options)
        self.assertIs(result, True)
        self.assertEqual(payload, {'flag': False})

    def test_mutation_inside_filter_is_seen_by_later_candidates(self):
        class MarkFunctions(functions.Functions):
            @functions.signature({'types': ['object']})
            def _func_mark(self, arg):
                arg['seen'] = True
                return arg

        options = Options(custom_functions=MarkFunctions())
        payload = {'rows': [
            {'id': 1, 'seen': False},
            {'id': 2, 'seen': False},
        ]}
        # The first candidate mutates itself; subsequent comparisons against
        # the same live objects must observe the mutated values.
        result = jmespath.search(
            "rows[?mark(@).seen == `true`].id", payload, options=options)
        self.assertEqual(result, [1, 2])
        self.assertEqual(payload, {'rows': [
            {'id': 1, 'seen': True},
            {'id': 2, 'seen': True},
        ]})

    def test_concurrent_searches_keep_their_own_data(self):
        compiled = jmespath.compile('items[?value == `1`]')
        options = Options()
        errors = []

        def worker(seed):
            try:
                for iteration in range(100):
                    payload = {
                        'items': [
                            {'value': 1, 'seed': seed, 'i': iteration},
                            {'value': True, 'seed': seed, 'i': iteration},
                            {'value': [1], 'seed': seed, 'i': iteration},
                        ]
                    }
                    snapshot = copy.deepcopy(payload)
                    result = compiled.search(payload, options=options)
                    expected = [
                        {'value': 1, 'seed': seed, 'i': iteration}]
                    assert result == expected, (seed, iteration, result)
                    assert payload == snapshot
            except Exception as exc:  # pragma: no cover - failure reporting
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,))
                   for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])

    def test_concurrent_searches_with_shared_options_and_cyclic_guard(self):
        options = Options()
        expression = jmespath.compile('a == b')

        def cyclic_worker():
            cyclic = {}
            cyclic['self'] = cyclic
            for _ in range(50):
                try:
                    expression.search(
                        {'a': cyclic, 'b': {}}, options=options)
                except ValueError:
                    continue
                errors.append('cycle not reported')

        def plain_worker():
            for _ in range(50):
                if not expression.search(
                        {'a': [1, 2], 'b': [1, 2]}, options=options):
                    errors.append('plain comparison failed')

        errors = []
        threads = [threading.Thread(target=cyclic_worker),
                   threading.Thread(target=plain_worker)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])


class PrivateFieldsIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.options = Options(private_fields=['password'])
        self.data = {
            'name': 'Ada',
            'password': 'secret',
            'profile': {'password': 'nested-secret', 'city': 'London'},
            'accounts': [
                {'id': 1, 'password': 'one'},
                {'id': 2, 'password': 'two'},
            ],
        }

    def test_existing_rejection_rules_still_apply(self):
        for expression in [
            '@ == `{}`',
            'profile == `{}`',
            'accounts == `[]`',
            'accounts != `[]`',
            'name == password',
            'contains(accounts, `x`)',
        ]:
            with self.subTest(expression=expression):
                with self.assertRaises(PermissionError):
                    jmespath.search(
                        expression, self.data, options=self.options)

    def test_public_comparisons_still_work(self):
        self.assertTrue(jmespath.search(
            "name == `Ada`", self.data, options=self.options))
        self.assertTrue(jmespath.search(
            "profile.city == `London`", self.data, options=self.options))
        self.assertTrue(jmespath.search(
            "accounts[0].id == `1`", self.data, options=self.options))
        self.assertTrue(jmespath.search(
            "contains(keys(@), `name`)",
            self.data, options=self.options))


if __name__ == '__main__':
    unittest.main()
