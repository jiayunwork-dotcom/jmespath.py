Private Fields
==============

``jmespath.Options`` can keep configured input field values out of query
results.  Pass a list of field names when constructing the options:

.. code-block:: python

    import jmespath

    private_fields = ["password", "ssn"]
    options = jmespath.Options(private_fields=private_fields)

    data = {
        "user": {
            "id": 7,
            "name": "Ada",
            "password": "secret value",
        }
    }

    jmespath.search("user.{id: id, name: name}", data, options=options)
    # {"id": 7, "name": "Ada"}

The same options can be used with a compiled expression:

.. code-block:: python

    expression = jmespath.compile("users[*].{id: id, name: name, email: email}")
    expression.search(data, options=options)

The list is copied when ``Options`` is constructed.  Every entry must be a
non-empty string; otherwise ``ValueError`` is raised.  ``None`` or an empty
list disables protection and preserves the normal JMESPath behavior.

When protection is enabled, ``dict_cls`` and ``custom_functions`` must both
remain ``None``.  Passing either of them together with a non-empty
``private_fields`` list raises ``ValueError``.

Projecting Public Fields From Arrays With Private Entries
---------------------------------------------------------

An array element may contain private keys.  Array projections are allowed to
enter those elements and select only public fields:

.. code-block:: python

    data = {
        "users": [
            {"id": 1, "name": "Ada", "email": "ada@example.com",
             "password": "one"},
            {"id": 2, "name": "Grace", "email": "grace@example.com",
             "ssn": "two"},
        ]
    }

    options = jmespath.Options(private_fields=["password", "ssn"])

    result = jmespath.search(
        "users[*].{id: id, name: name, email: email}",
        data,
        options=options,
    )
    # [
    #     {"id": 1, "name": "Ada", "email": "ada@example.com"},
    #     {"id": 2, "name": "Grace", "email": "grace@example.com"},
    # ]

Filtering and sorting can happen before the public projection:

.. code-block:: python

    jmespath.search(
        "users[?active == `true`].[id, name]",
        data,
        options=options,
    )

    jmespath.search(
        "sort_by(users, &id)[*].{id: id, name: name}",
        data,
        options=options,
    )

    jmespath.search(
        "min_by(users, &id).{id: id, name: name}",
        data,
        options=options,
    )

Direct access to a configured input key, including a private key whose value
is ``null``, raises ``PermissionError``.  Object value projections (``foo.*``)
and ``values(foo)`` also reject a direct private entry.  Comparison operands,
ordinary built-in function arguments, and the final query result are checked
recursively for private input entries.

The metadata functions ``length``, ``type``, and ``keys`` continue to return
lengths, JMESPath types, and key names.  In particular, ``keys`` may return
configured key names; it does not return their values.  The higher-order
functions ``map``, ``sort_by``, ``min_by``, and ``max_by`` may receive arrays
that contain private entries, but expressions evaluated against array
elements remain subject to the same field and value restrictions.

A mapping created by the query itself is not an input mapping.  Thus an output
key with the same name as a configured private field can still be created and
read when its value comes from a public expression or literal:

.. code-block:: python

    jmespath.search(
        "{password: name}.password",
        {"name": "Ada", "password": "original-secret"},
        options=options,
    )
    # "Ada"

Privacy checks are read-only: a successful or rejected search does not modify
the input tree.  A compiled expression can be searched concurrently with
different input data or ``Options`` instances because each search creates its
own interpreter and privacy guard.
