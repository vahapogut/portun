# Value semantics

In Portun, lists, dicts, tuples and records are **values**, like numbers and strings.
Storing one somewhere (assigning it, passing it to a function, putting it in another list)
stores a copy. Two variables never share the same list.

This is the main place where Portun behaves differently from Python in the code it accepts.
Portun leaves much of Python out (classes, exceptions, `async`, `lambda`: see
[E113](errors/E113.md)); code written with what it has otherwise behaves much as in Python.

Every example on this page is run by the test suite (`tests/docs/`), and its output is
checked.

## Why

Portun tracks where data comes from: whether it is trusted, and whether it is private. That
information belongs to values. If two names could point at the same list, a change made
through one name would silently change what the other name sees, and a checker reading the
program line by line could miss it. With value semantics every change happens at a variable
the checker can see. This is what lets Portun reject an unsafe program before it runs,
instead of hoping to catch it afterwards.

## Assignment copies

```portun
original = ["draft"]
copy = original
copy.append("final")
print(original)
print(copy)
```

```output
['draft']
['draft', 'final']
```

In Python both lines would print `['draft', 'final']`, because `copy` and `original` would
be two names for one list.

## Calling a function copies the arguments

A function works on its own copy. To give a changed value back, return it:

```portun
def add_signature(lines):
    lines.append("-- sent by Portun")
    return lines

body = ["Hello"]
signed = add_signature(body)
print(body)
print(signed)
```

```output
['Hello']
['Hello', '-- sent by Portun']
```

Because of this, default arguments are fresh on every call. The classic Python surprise
does not exist in Portun:

```portun
def collect(item, bucket=[]):
    bucket.append(item)
    return bucket

print(collect(1))
print(collect(2))
```

```output
[1]
[2]
```

## Storing into a container copies

Putting a value into a list or dict stores a copy of it, so changing the original later does
not change the container, and the other way round:

```portun
row = [0, 0]
grid = [row, row]
grid[0][0] = 1
row.append(9)
print(grid)
print(row)
```

```output
[[1, 0], [0, 0]]
[0, 0, 9]
```

The same holds for `append`, `extend`, `insert`, `update`, `d[key] = value` and the `*`
operator: `[[0] * 2] * 2` builds a grid whose rows are independent once it is stored.

## Records are values too

A `record` value follows the same rules: storing it copies it, so changing a field of the copy
never changes the original. Records compare by value.

```portun
record Route:
    to: str
    subject: str

first = Route(to="team@example.com", subject="Weekly digest")
second = first
second.to = "boss@example.com"
print(first.to)
print(second)
print(first == Route(to="team@example.com", subject="Weekly digest"))
```

```output
team@example.com
Route(to='boss@example.com', subject='Weekly digest')
True
```

### Copying a mixed record

A direct record copy carries its field labels and the decisions that selected it.
If `b = a` and then `b.order_id = b.body`, the new ID in `b` has the body's
label. The value and label of `a.order_id` stay unchanged. The same copy rule
applies to function arguments and returns. A constructor never vouches for its
arguments, even when a field has a `trusted[T]` annotation.

A whole-record operation retains all contributing labels, including past mutations.
Lists and dictionaries keep an aggregate label. An unchanged extern
`list[Record]` with trusted fields also carries one immutable field template.
A value copy keeps it. Plain iteration and a single unfiltered list comprehension
use it for the loop variable. Appending or replacing an element discards it
on the changed copy. Indexing and transformed lists use the aggregate. For example, `[a][0].order_id` can
be untrusted even when `a.order_id` was trusted. A nested field update or a
mutating method also loses field precision. See [field labels](spec.md#field-labels).

## Loops work on a snapshot

A `for` loop goes over a snapshot of the sequence taken when the loop starts, and the loop
variable is a copy of the item. Changing the loop variable does not change the list, and
changing the list does not change the loop:

```portun
rows = [[1], [2]]
for row in rows:
    row.append(0)
print(rows)

numbers = [1, 2]
for n in numbers:
    numbers.append(n * 10)
print(numbers)
```

```output
[[1], [2]]
[1, 2, 10, 20]
```

To change the items of a list, build a new list, or assign by index:

```portun
rows = [[1], [2]]
for i in range(len(rows)):
    rows[i].append(0)
print(rows)
```

```output
[[1, 0], [2, 0]]
```

## Reading does not copy

Copies are made when a value is *stored*, not when it is read. Reading `rows[0]`, passing a
list to `len` or `print`, or comparing two lists makes no copy, so value semantics costs
nothing in code that only reads.

## Functions cannot change variables around them

A function may read the variables of the code around it, but it may not change them. The
checker reports `E202`, before the program runs:

```portun
log = []

def remember(item):
    log.append(item)
```

```error
error[E202]: cannot modify 'log' here: it belongs to an enclosing scope
 --> example.portun:4:5
  |
4 |     log.append(item)
  |     ^^^^^^^^^^^^^^^^
  |
  = help: pass it to the function as an argument and return the new value
```

Pass the value in and return the new value instead:

```portun
def remember(log, item):
    log.append(item)
    return log

log = []
log = remember(log, "first")
log = remember(log, "second")
print(log)
```

```output
['first', 'second']
```

## Temporary values cannot be changed

Changing a value that is not stored in a variable would have no visible effect, so it is an
error (`E203`):

```portun
def make_list():
    return [1, 2]

make_list().append(3)
```

```error
error[E203]: cannot modify a temporary value with '.append()'
 --> example.portun:4:1
  |
4 | make_list().append(3)
  | ^^^^^^^^^^^^^^^^^^^^^
  |
  = help: store the value in a variable first
```

## Methods are not values

`items.append` without a call is an error. A stored method would let other code change
`items` from somewhere the checker cannot see:

```portun
items = []
add = items.append
```

```error
error[R310]: methods cannot be used as values; call `.append(...)` directly
 --> example.portun:2:7
  |
2 | add = items.append
  |       ^^^^^^^^^^^^
```

## Built-ins return lists

Where Python returns a view or an iterator, Portun returns a list: `enumerate`, `zip`,
`dict.keys()`, `dict.values()` and `dict.items()`. A view would change when the dict
changes, which is exactly the sharing that value semantics rules out.

```portun
prices = {"tea": 3, "cake": 5}
print(prices.keys())
print(prices.items())
print(enumerate(["a", "b"]))
```

```output
['tea', 'cake']
[('tea', 3), ('cake', 5)]
[(0, 'a'), (1, 'b')]
```

## `is` compares only with None, True and False

Because values are copied, asking whether two lists are "the same object" has no useful
answer. `is` and `is not` work when one side is `None`, `True` or `False`; use `==` to
compare values.

```portun
result = None
print(result is None)
print([1, 2] == [1, 2])
```

```output
True
True
```

## Summary

| Code                          | Python                       | Portun                            |
| ----------------------------- | ---------------------------- | --------------------------------- |
| `b = a; b.append(1)`          | changes `a` too              | changes only `b`                  |
| `b = a; b.field = 1` (record) | changes `a` too (objects)    | changes only `b`                  |
| `f(xs)` where `f` appends     | changes `xs`                 | `xs` unchanged; return the result |
| `def f(x=[])`                 | one list shared by all calls | a fresh list on every call        |
| `for row in rows: row.append` | changes `rows`               | `rows` unchanged                  |
| `grid = [[0] * 2] * 2`        | rows are the same list       | rows are independent              |
| inner function changes outer  | allowed with `nonlocal`      | `E202`; return a new value        |
| `d.keys()`, `zip(...)`        | view / iterator              | list                              |
| `a is b` for two lists        | identity test                | `R303`; use `==`                  |
