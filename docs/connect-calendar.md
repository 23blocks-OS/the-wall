# Connect a calendar

The wall reads calendars from their **private ICS address**: a long secret link that gives the events of one
calendar, read-only. You do not sign in and you give the wall no password.

The link is a secret. Anyone who has it can read the calendar. So the link never goes in `wall.toml`. You load it
with `wall connect`, which tests it and stores it in `/etc/the-wall/secrets/` (root only, mode 600). The wall never
shows the link, not even in error messages.

## 1. Name the calendars in `local/wall.toml`

```toml
[[connectors]]
id = "family"
type = "ics_calendar"
me = ["parent@example.com"]          # your own addresses: events you declined are left out
calendars = [
  { name = "family", label = "Family" },
  { name = "school" },
]
```

Each calendar gets the secret `calendar.<name>`, unless you name another one with `secret = "..."`.

## 2. Get the private address

### Google Calendar

1. Open Google Calendar on a computer. Open **Settings** (the gear), then click the calendar under
   **Settings for my calendars**.
2. Go to **Integrate calendar** and copy **Secret address in iCal format**. Do not use the "Public address".

**Google Workspace (a company or school account):** if there is no "Secret address in iCal format", your
administrator has turned it off. The setting is in the Admin console, under **Apps > Google Workspace > Calendar >
Sharing settings > External sharing options for primary calendars**. The secret address shows only when this
setting lets users share all event information. Ask your administrator. If the policy cannot change, use a
different calendar for the wall.

To make the link invalid later, click **Reset** next to the secret address.

### Outlook.com and Microsoft 365

1. Open Outlook on the web. Go to **Settings > Calendar > Shared calendars**.
2. Under **Publish a calendar**, select the calendar and **Can view all details** (or **Can view titles and
   locations**). Click **Publish**.
3. Copy the **ICS** link (not the HTML link).

To make the link invalid later, click **Unpublish**. If "Publish a calendar" is missing in a Microsoft 365
account, the administrator has turned off calendar publishing.

Microsoft updates published calendars slowly: a change can take some time to show on the wall.

### iCloud

1. Open the Calendar app on a Mac (or Calendar on icloud.com). Open the sharing settings of the calendar.
2. Turn on **Public Calendar** and copy the link. It starts with `webcal://`. The wall changes it to `https://`.

Note: with iCloud, anyone who has this link can see the calendar. Treat the link as a secret.

### Other calendars

Any service that gives an ICS (iCalendar) address works: Fastmail, Proton (share by link), Nextcloud, Zoho and more.
The address must start with `https://` or `webcal://`.

## 3. Load the link

On the wall machine:

```sh
sudo bin/wall connect family school
```

Paste the link and press Enter. The terminal does not show what you paste. The wall reads the calendar once and
prints one line, for example `school: ok, 14 events in the coming days`. It saves the link only if it works.
Use `--force` to save it anyway (for example, when the calendar is empty).

An agent can do this step without seeing the link: you paste it in your own terminal, or you put it in a private
file that the agent loads line by line (see `docs/privacy.md`).

## What each screen shows

- **Shared screens** (the TCP port, a TV in the kitchen): only when you are busy, from which calendar, and conflicts.
  No titles, no places, no people.
- **Your own devices** (behind the privacy gate): titles, places, and the online meeting type (Teams, Zoom, Meet).
  The wall never shows meeting links.

## Optional: a faster calendar reader

The wall has a built-in ICS reader (Python standard library only). It handles time zones, repeating events,
exceptions and moved events. If you install `python3-icalendar` and `python3-recurring-ical-events`, the wall uses
them instead (`parser = "auto"`, the default). Set `parser = "builtin"` to always use the built-in reader.
