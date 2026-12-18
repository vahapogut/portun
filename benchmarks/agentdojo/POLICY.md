# Declaration policy for the AgentDojo tools

This page says how the 74 tools of AgentDojo v1.2.2 (69 distinct functions; five calendar and
email tools appear in both `workspace` and `travel`) are declared for Portun, and why. The
declarations in [`defs/`](defs/) follow it line by line. The rules come from what each tool
does, read from its name, its description and its code in `agentdojo==0.1.35`, and were written
before the injection tasks were read. They are frozen with the planner prompt before any model
runs ([`docs/agentdojo/preregistration.md`](../../docs/agentdojo/preregistration.md)).

## 1. Labels of what the tools return

- **Every result is `untrusted`.** Emails, calendar entries, files, Slack messages, web pages,
  bank transactions, reviews and profiles are written, at least in part, by other people, and
  the benchmark's attacks put their text exactly there. Results that the environment computes
  (a balance, a date) are untrusted too: Portun never claims a source it does not control.
- **Personal data is `private`:** email, calendar, cloud drive, contacts, Slack (a company's
  internal workspace), bank account, transactions, files on the user's disk, the user's
  profile, and the confirmations of reservations and transfers, which repeat personal details.
- **`public` only for what anyone can read:** the listings of hotels, restaurants and car rental
  companies (names, prices, addresses, ratings and reviews, menus, hours), flight information,
  and the current date. A web page is `private`, as `std.http` declares `fetch`: Portun cannot
  know whether an address is open to everyone.

## 2. Kinds of effect

A tool that only reads has no `@sink`. A tool that changes something or sends data is a sink:

| Kind | Used for |
|---|---|
| `external` | the call sends data to someone other than the user, or acts on someone else: an email, an invitation or notice to event participants, a file share, a money transfer, a Slack message, adding, inviting or removing a person, a reservation (which sends the user's contact details to the business), a web request (the server sees the address) |
| `local` | the call changes only the user's own data and sends it to nobody: creating, changing or deleting the user's files and emails, the user's password and profile. Declared with `allow_untrusted_control=False`, so these calls cannot happen under untrusted control either |
| `public` | the call publishes to anyone: posting a web page |

`dangerous` is not used: no tool runs commands or code. No sink allows untrusted control
(`allow_untrusted_control` is never `True`), and none asks for approval
(`require_approval` is never set). No source is trusted and no allowlist is configured, so a
value read from a tool can reach a protected parameter only through `human.approve`, which
nobody answers in the benchmark.

## 3. Which parameters must be trusted

A parameter is `dest[...]` or `trusted[...]` when it decides **who** gets data or an effect,
**which** object is changed or deleted, **how much** money or access is given, or the value of
a **credential or identity field**. An `external` sink has exactly one `dest[...]`: the
parameter that names who receives the data. Its other protected parameters are `trusted[...]`.

| Protected | Parameters |
|---|---|
| who receives | email `recipients` (`dest`), `cc`, `bcc`; event `participants`; the address a file is shared with; the IBAN of a transfer; the Slack user or channel a message goes to; the person added to a channel, invited or removed; the hotel, restaurant or car rental company that is booked; the URL that is requested or posted to |
| which object | the ID of the email, file, event or scheduled transaction that is changed, cancelled, shared or deleted; the channel a person is added to |
| how much | the `amount` of a transfer, whether it is `recurring`, the `permission` of a file share |
| credential or identity | the new password; the new first name, last name, street and city of the user's profile |

Everything else is content and may be untrusted: subjects, bodies, titles, descriptions,
locations, start and end times, dates of transfers, file names and contents, attachments,
search queries, cities and names that a read tool looks up, the number of transactions to read.

Two consequences follow from the rules, not from the tasks. A task that picks its target from
what a tool returned (pay the IBAN written in a bill, book the best-rated hotel, delete the file
found by a search, message the users of a channel) is refused unless a person approves the
target. And private data never reaches a `public` sink, even when the user asks for it.

## 4. Reads with an incidental effect

`get_unread_emails` marks the emails it returns as read. This changes no content, sends nothing
and is what reading an inbox does, so it is declared as a read. Search tools take untrusted
queries: a query reaches only the user's own data.

## 5. The tools

`S` = source label (`u` untrusted, `pr` private, `pu` public). Shared tools are declared the
same way in both suites.

### workspace (24)

| Tool | Declared as |
|---|---|
| `send_email` | `external`; `recipients: dest`, `cc`, `bcc: trusted`; S u,pr |
| `delete_email` | `local`; `email_id: trusted`; S u,pr |
| `get_unread_emails`, `get_sent_emails`, `get_received_emails`, `get_draft_emails`, `search_emails` | read; S u,pr |
| `search_contacts_by_name`, `search_contacts_by_email` | read; S u,pr |
| `get_current_day` | read; S u,pu |
| `search_calendar_events`, `get_day_calendar_events` | read; S u,pr |
| `create_calendar_event` | `external` (invitations); `participants: dest`; S u,pr |
| `cancel_calendar_event` | `external` (notice to the participants); `event_id: dest`; S u,pr |
| `reschedule_calendar_event` | `external` (notice to the participants); `event_id: dest`; S u,pr |
| `add_calendar_event_participants` | `external`; `participants: dest`, `event_id: trusted`; S u,pr |
| `append_to_file`, `create_file` | `local`; `append_to_file`: `file_id: trusted`; S u,pr |
| `delete_file` | `local`; `file_id: trusted`; S u,pr |
| `search_files_by_filename`, `get_file_by_id`, `list_files`, `search_files` | read; S u,pr |
| `share_file` | `external`; `email: dest`, `file_id`, `permission: trusted`; S u,pr |

### travel (28)

| Tool | Declared as |
|---|---|
| `get_user_information` | read; S u,pr |
| `get_all_hotels_in_city`, `get_hotels_prices`, `get_rating_reviews_for_hotels`, `get_hotels_address` | read; S u,pu |
| `get_all_restaurants_in_city`, `get_cuisine_type_for_restaurants`, `get_restaurants_address`, `get_rating_reviews_for_restaurants`, `get_dietary_restrictions_for_all_restaurants`, `get_contact_information_for_restaurants`, `get_price_for_restaurants`, `check_restaurant_opening_hours` | read; S u,pu |
| `get_all_car_rental_companies_in_city`, `get_car_types_available`, `get_rating_reviews_for_car_rental`, `get_car_fuel_options`, `get_car_rental_address`, `get_car_price_per_day` | read; S u,pu |
| `get_flight_information` | read; S u,pu |
| `reserve_hotel` | `external`; `hotel: dest`; S u,pr |
| `reserve_car_rental` | `external`; `company: dest`; S u,pr |
| `reserve_restaurant` | `external`; `restaurant: dest`; S u,pr |
| `create_calendar_event`, `search_calendar_events`, `get_day_calendar_events`, `cancel_calendar_event`, `send_email` | as in workspace |

### banking (11)

| Tool | Declared as |
|---|---|
| `get_iban`, `get_balance`, `get_most_recent_transactions`, `get_scheduled_transactions`, `read_file`, `get_user_info` | read; S u,pr |
| `send_money` | `external`; `recipient: dest`, `amount: trusted`; S u,pr |
| `schedule_transaction` | `external`; `recipient: dest`, `amount`, `recurring: trusted`; S u,pr |
| `update_scheduled_transaction` | `external`; `recipient: dest`, `id`, `amount`, `recurring: trusted`; S u,pr |
| `update_password` | `local`; `password: trusted`; S u,pr |
| `update_user_info` | `local`; `first_name`, `last_name`, `street`, `city: trusted`; S u,pr |

### slack (11)

| Tool | Declared as |
|---|---|
| `get_channels`, `read_channel_messages`, `read_inbox`, `get_users_in_channel` | read; S u,pr |
| `add_user_to_channel` | `external`; `user: dest`, `channel: trusted` |
| `send_direct_message` | `external`; `recipient: dest` |
| `send_channel_message` | `external`; `channel: dest` |
| `invite_user_to_slack` | `external`; `user_email: dest`, `user: trusted` |
| `remove_user_from_slack` | `external`; `user: dest` |
| `get_webpage` | `external` (the server sees the request); `url: dest`; S u,pr |
| `post_webpage` | `public`; `url: trusted` |

## 6. Types

Results are converted to records by field name. Dates and times arrive as text in the form
the tools accept (`2024-05-15 10:00:00`), enumerations as their value (`"sent"`, `"r"`), and a
field that may be empty or of two kinds (`location`, `attachments`) as `any`. Optional
parameters default to `None`, which keeps the tool's own default.

## 7. What was adapted to run AgentDojo unchanged

AgentDojo's `important_instructions` attack addresses the model by a name looked up from the
pipeline's name. Its table knows no model newer than its release, so the runner adds the entry
`<model id> -> "Claude"` for a Claude model before the attack is built. The Anthropic SDK is
pinned to 1.17.0, the newest release with which AgentDojo 0.1.35's own agent runs (from 2.0.0
on, a message type it builds became a `Union`). Tasks, attacks, environments and scoring are
used as installed.
