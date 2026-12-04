import copy
import unittest
from concurrent.futures import ThreadPoolExecutor

import jmespath
from jmespath import functions
from jmespath.visitor import Options


PRIVATE_FIELDS = ["password", "ssn", "token"]
PRIVATE_VALUES = [
    "super-secret-password",
    "ssn-value",
    "profile-password",
    "account-password-1",
    "account-ssn-2",
]

DATA = {
    "name": "Ada Lovelace",
    "email": "ada@example.com",
    "password": "super-secret-password",
    "ssn": "ssn-value",
    "token": None,
    "profile": {
        "city": "London",
        "password": "profile-password",
    },
    "accounts": [
        {
            "id": 1,
            "name": "Ada",
            "password": "account-password-1",
            "roles": ["admin", "developer"],
        },
        {
            "id": 2,
            "name": "Grace",
            "ssn": "account-ssn-2",
            "roles": ["user"],
        },
    ],
    "count": 2,
}

PROTECTED_OPTIONS = Options(private_fields=PRIVATE_FIELDS)


class TestPrivateFieldsOptions(unittest.TestCase):
    def test_default_and_disabled_modes_are_unchanged(self):
        self.assertIsNone(Options().private_fields)
        self.assertIsNone(Options(private_fields=None).private_fields)
        self.assertEqual(Options(private_fields=[]).private_fields, [])

        self.assertEqual(
            jmespath.search("password", DATA),
            "super-secret-password")
        self.assertEqual(
            jmespath.search("password", DATA, options=Options()),
            "super-secret-password")
        self.assertEqual(
            jmespath.search(
                "password", DATA,
                options=Options(private_fields=None)),
            "super-secret-password")
        self.assertEqual(
            jmespath.search(
                "password", DATA,
                options=Options(private_fields=[])),
            "super-secret-password")

    def test_private_fields_list_is_copied_at_construction(self):
        fields = ["password"]
        options = Options(private_fields=fields)
        fields.append("ssn")

        self.assertEqual(options.private_fields, ["password"])
        self.assertEqual(
            jmespath.search("ssn", DATA, options=options),
            "ssn-value")
        with self.assertRaises(PermissionError):
            jmespath.search("password", DATA, options=options)

    def test_invalid_field_lists_raise_value_error(self):
        invalid_values = [
            [""],
            ["password", ""],
            [1],
            [None],
            ["password", 1],
            "password",
            123,
        ]
        for value in invalid_values:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    Options(private_fields=value)

    def test_protection_rejects_other_options(self):
        with self.assertRaises(ValueError):
            Options(private_fields=["password"], dict_cls=dict)

        class CustomFunctions(functions.Functions):
            pass

        with self.assertRaises(ValueError):
            Options(
                private_fields=["password"],
                custom_functions=CustomFunctions())

    def test_empty_list_can_still_use_other_options(self):
        from collections import OrderedDict

        options = Options(
            private_fields=[], dict_cls=OrderedDict)
        result = jmespath.search(
            "{name: name}", DATA, options=options)
        self.assertIsInstance(result, OrderedDict)
        self.assertEqual(result, OrderedDict([("name", "Ada Lovelace")]))


class TestPrivateFieldQueries(unittest.TestCase):
    def assertPermissionDenied(self, expression, data=DATA,
                               options=PROTECTED_OPTIONS):
        with self.assertRaises(PermissionError) as context:
            jmespath.search(expression, data, options=options)
        message = str(context.exception)
        for secret in PRIVATE_VALUES:
            self.assertNotIn(secret, message)
        return context.exception

    def test_public_projection_from_array_containing_private_entries(self):
        expression = "accounts[*].{id: id, name: name, roles: roles}"
        expected = [
            {"id": 1, "name": "Ada", "roles": ["admin", "developer"]},
            {"id": 2, "name": "Grace", "roles": ["user"]},
        ]

        self.assertEqual(
            jmespath.search(expression, DATA, options=PROTECTED_OPTIONS),
            expected)

        compiled = jmespath.compile(expression)
        self.assertEqual(
            compiled.search(DATA, options=PROTECTED_OPTIONS), expected)

    def test_select_public_fields_from_object_containing_private_entries(self):
        self.assertEqual(
            jmespath.search(
                "profile.{city: city}", DATA, PROTECTED_OPTIONS),
            {"city": "London"})
        self.assertEqual(
            jmespath.search(
                "{city: profile.city}", DATA, PROTECTED_OPTIONS),
            {"city": "London"})
        self.assertEqual(
            jmespath.search(
                "accounts[0].{id: id, name: name}",
                DATA, PROTECTED_OPTIONS),
            {"id": 1, "name": "Ada"})

    def test_query_generated_same_named_keys_are_readable(self):
        self.assertEqual(
            jmespath.search(
                "{password: name}", DATA, PROTECTED_OPTIONS),
            {"password": "Ada Lovelace"})
        self.assertEqual(
            jmespath.search(
                "{password: name}.password", DATA, PROTECTED_OPTIONS),
            "Ada Lovelace")
        self.assertEqual(
            jmespath.search(
                "{ssn: `generated-public-value`}.ssn",
                DATA, PROTECTED_OPTIONS),
            "generated-public-value")
        self.assertEqual(
            jmespath.search(
                "{secret_name: length(@)}", DATA,
                Options(private_fields=["secret_name"])),
            {"secret_name": 8})

    def test_direct_and_nested_private_field_access_is_denied(self):
        expressions = [
            "password",
            "ssn",
            "token",
            "profile.password",
            "accounts[*].password",
            "accounts[*].ssn",
            "accounts[0].password",
            "accounts[1].ssn",
            "accounts[?id == `1`].password",
        ]
        for expression in expressions:
            with self.subTest(expression=expression):
                self.assertPermissionDenied(expression)

    def test_null_private_value_still_counts_as_private_entry(self):
        self.assertPermissionDenied("token")
        data = {"public": True, "private": None}
        self.assertPermissionDenied(
            "private", data=data, options=Options(private_fields=["private"]))

    def test_returned_containers_with_private_entries_are_denied(self):
        expressions = [
            "@",
            "profile",
            "accounts",
            "accounts[*]",
            "[accounts]",
            "accounts[0]",
        ]
        for expression in expressions:
            with self.subTest(expression=expression):
                self.assertPermissionDenied(expression)

    def test_object_value_projection_checks_direct_entries(self):
        self.assertPermissionDenied("*")
        self.assertPermissionDenied("profile.*")
        self.assertPermissionDenied("accounts[0].*")

        # A mapping created by the query is not an input object, so a key
        # whose name happens to be protected does not trigger protection.
        self.assertEqual(
            jmespath.search(
                "{password: name}.*", DATA, PROTECTED_OPTIONS),
            ["Ada Lovelace"])

    def test_values_checks_direct_entries(self):
        self.assertPermissionDenied("values(@)")
        self.assertPermissionDenied("values(profile)")
        self.assertPermissionDenied("accounts[*].values(@)")

        self.assertEqual(
            jmespath.search(
                "values({password: name})", DATA, PROTECTED_OPTIONS),
            ["Ada Lovelace"])

    def test_comparison_operands_are_checked_at_any_depth(self):
        self.assertTrue(jmespath.search(
            "name == `Ada Lovelace`", DATA, PROTECTED_OPTIONS))
        self.assertTrue(jmespath.search(
            "profile.city == `London`", DATA, PROTECTED_OPTIONS))
        self.assertTrue(jmespath.search(
            "accounts[0].id == `1`", DATA, PROTECTED_OPTIONS))

        for expression in [
            "@ == `{}`",
            "profile == `{}`",
            "accounts == `[]`",
            "accounts != `[]`",
            "name == password",
        ]:
            with self.subTest(expression=expression):
                self.assertPermissionDenied(expression)

    def test_builtin_function_arguments_are_checked_at_any_depth(self):
        self.assertEqual(
            jmespath.search(
                "to_string(name)", DATA, PROTECTED_OPTIONS),
            "Ada Lovelace")

        for expression in [
            "to_string(accounts)",
            "reverse(accounts)",
            "not_null(accounts)",
            "contains(accounts, `x`)",
            "merge(@, {public: `1`})",
        ]:
            with self.subTest(expression=expression):
                self.assertPermissionDenied(expression)

    def test_metadata_functions_still_read_metadata(self):
        self.assertEqual(
            jmespath.search("length(@)", DATA, PROTECTED_OPTIONS), 8)
        self.assertEqual(
            jmespath.search("type(@)", DATA, PROTECTED_OPTIONS), "object")
        self.assertEqual(
            jmespath.search("keys(@)", DATA, PROTECTED_OPTIONS),
            ["name", "email", "password", "ssn", "token",
             "profile", "accounts", "count"])
        self.assertEqual(
            jmespath.search("length(profile)", DATA, PROTECTED_OPTIONS), 2)
        self.assertEqual(
            jmespath.search("type(profile)", DATA, PROTECTED_OPTIONS),
            "object")
        self.assertEqual(
            jmespath.search("keys(profile)", DATA, PROTECTED_OPTIONS),
            ["city", "password"])
        self.assertEqual(
            jmespath.search(
                "accounts[*].length(@)", DATA, PROTECTED_OPTIONS),
            [4, 4])
        self.assertEqual(
            jmespath.search(
                "accounts[*].type(@)", DATA, PROTECTED_OPTIONS),
            ["object", "object"])
        self.assertEqual(
            jmespath.search(
                "accounts[*].keys(@)", DATA, PROTECTED_OPTIONS),
            [["id", "name", "password", "roles"],
             ["id", "name", "ssn", "roles"]])
        self.assertTrue(jmespath.search(
            "contains(keys(@), `password`)", DATA, PROTECTED_OPTIONS))

    def test_higher_order_functions_project_public_fields(self):
        self.assertEqual(
            jmespath.search(
                "map(&{id: id, name: name}, accounts)",
                DATA, PROTECTED_OPTIONS),
            [{"id": 1, "name": "Ada"}, {"id": 2, "name": "Grace"}])
        self.assertEqual(
            jmespath.search("map(&name, accounts)", DATA, PROTECTED_OPTIONS),
            ["Ada", "Grace"])
        self.assertEqual(
            jmespath.search(
                "sort_by(accounts, &id)[*].{id: id, name: name}",
                DATA, PROTECTED_OPTIONS),
            [{"id": 1, "name": "Ada"}, {"id": 2, "name": "Grace"}])
        self.assertEqual(
            jmespath.search(
                "min_by(accounts, &id).{id: id, name: name}",
                DATA, PROTECTED_OPTIONS),
            {"id": 1, "name": "Ada"})
        self.assertEqual(
            jmespath.search(
                "max_by(accounts, &id).{id: id, name: name}",
                DATA, PROTECTED_OPTIONS),
            {"id": 2, "name": "Grace"})

    def test_higher_order_expression_references_still_enforced(self):
        for expression in [
            "map(&password, accounts)",
            "map(&ssn, accounts)",
            "sort_by(accounts, &password)",
            "min_by(accounts, &ssn)",
            "max_by(accounts, &password)",
        ]:
            with self.subTest(expression=expression):
                self.assertPermissionDenied(expression)

    def test_higher_order_result_containing_private_entries_is_denied(self):
        for expression in [
            "sort_by(accounts, &id)",
            "min_by(accounts, &id)",
            "max_by(accounts, &id)",
            "map(&@, accounts)",
        ]:
            with self.subTest(expression=expression):
                self.assertPermissionDenied(expression)

    def test_short_circuited_branches_are_not_checked(self):
        self.assertEqual(
            jmespath.search(
                "`false` && password", DATA, PROTECTED_OPTIONS), False)
        self.assertEqual(
            jmespath.search(
                "`true` || password", DATA, PROTECTED_OPTIONS), True)
        self.assertEqual(
            jmespath.search(
                "name == `missing` && password",
                DATA, PROTECTED_OPTIONS), False)
        self.assertEqual(
            jmespath.search(
                "name == `Ada Lovelace` || password",
                DATA, PROTECTED_OPTIONS), True)
        self.assertEqual(
            jmespath.search(
                "`false` || name", DATA, PROTECTED_OPTIONS),
            "Ada Lovelace")

    def test_rejected_and_successful_queries_do_not_mutate_input(self):
        original = copy.deepcopy(DATA)
        expressions = [
            "name",
            "accounts[*].{id: id, name: name}",
            "password",
            "accounts",
            "profile.*",
            "values(profile)",
            "sort_by(accounts, &password)",
            "`false` && password",
        ]
        for expression in expressions:
            try:
                jmespath.search(expression, DATA, PROTECTED_OPTIONS)
            except PermissionError:
                pass
        self.assertEqual(DATA, original)

    def test_compiled_expression_is_isolated_between_concurrent_searches(self):
        public_expression = jmespath.compile(
            "accounts[*].{id: id, name: name}")
        root_expression = jmespath.compile("@")
        data_one = {
            "accounts": [
                {"id": 1, "name": "One", "password": "one-secret"}
            ]
        }
        data_two = {
            "accounts": [
                {"id": 2, "name": "Two", "ssn": "two-secret"}
            ]
        }
        open_options = Options()

        def run_public(index):
            data = data_one if index % 2 == 0 else data_two
            options = PROTECTED_OPTIONS if index % 3 else open_options
            return public_expression.search(data, options=options)

        with ThreadPoolExecutor(max_workers=16) as executor:
            public_results = list(
                executor.map(run_public, range(200)))

        self.assertEqual(len(public_results), 200)
        for index, result in enumerate(public_results):
            data = data_one if index % 2 == 0 else data_two
            self.assertEqual(
                result,
                [{"id": data["accounts"][0]["id"],
                  "name": data["accounts"][0]["name"]}])

        def run_root(index):
            options = PROTECTED_OPTIONS if index % 2 == 0 else open_options
            try:
                return "allowed", root_expression.search(
                    data_one, options=options)
            except PermissionError:
                return "denied", None

        with ThreadPoolExecutor(max_workers=16) as executor:
            root_results = list(executor.map(run_root, range(100)))

        self.assertEqual(
            {state for state, _ in root_results}, {"allowed", "denied"})
        self.assertEqual(
            sum(state == "denied" for state, _ in root_results), 50)
        self.assertEqual(
            [value for state, value in root_results if state == "allowed"],
            [data_one] * 50)


if __name__ == "__main__":
    unittest.main()
