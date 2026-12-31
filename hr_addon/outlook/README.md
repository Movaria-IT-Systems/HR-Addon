# Absences in Outlook

Writes approved leave into the employee's own Outlook calendar, and removes the
entry when the request is cancelled. Off by default. Switch: HR Addon Settings, tab **Outlook**.

| In the DMS | In Outlook | Shown as |
| --- | --- | --- |
| Leave of the **Vacation Leave Type** | Urlaub | Out of office |
| Every other leave type, sickness included | Abwesend | Out of office |

- Home office is not written: the person is at work, and an entry only gets in the way when others
  plan a meeting.
- A half day is an entry with times. When nobody said which half, it is an all-day
  "(halber Tag)" entry shown as free.
- Leave type and note are never sent to Microsoft.
- An entry the employee deletes in Outlook is not written again. Deleting it cancels nothing in the DMS.
- Only requests that begin on or after **Start Date** are written. Entries of the past stay.
- The mailbox is the **User ID** of the Employee.

## Set up the access at Microsoft

Needs an administrator of Entra ID and of Exchange Online. The aim: the application may use the
calendars of the employees, and no other mailbox.

1. **Entra ID → App registrations → New registration.** One application for this purpose only, no
   redirect address.
2. **Certificates & secrets → New client secret.** Note the value and the day it expires (at most
   24 months). When it expires, no entry is written until a new one is saved in the settings.
3. **Do not add an API permission.** `Calendars.ReadWrite` given in Entra holds for every mailbox
   of the company. It adds to the rights below, so the limit would have no effect.
4. **Create a mail-enabled security group** with all employees. Only direct members count, not
   groups inside the group. New employees must be added.
5. **Exchange Online PowerShell.** Take both IDs from *Enterprise applications*, not from
   *App registrations*: the object ID differs.

   ```powershell
   Connect-ExchangeOnline
   New-ServicePrincipal -AppId <application id> -ObjectId <object id> -DisplayName "DMS Absences"
   $group = (Get-DistributionGroup "<group>").DistinguishedName
   New-ManagementScope -Name "DMS Absences" -RecipientRestrictionFilter "MemberOfGroup -eq '$group'"
   New-ManagementRoleAssignment -App <application id> -Role "Application Calendars.ReadWrite" -CustomResourceScope "DMS Absences"
   ```

6. **Check the limit.** The first must say `InScope: True`, the second `False`.

   ```powershell
   Test-ServicePrincipalAuthorization -Identity <application id> -Resource <mailbox in the group>
   Test-ServicePrincipalAuthorization -Identity <application id> -Resource <mailbox outside>
   ```

Changes can take up to two hours. Source:
<https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac>

The application can technically read every appointment in these calendars. This code reads only the
ID of entries it wrote itself. Tell the employees before the start, and add it to the record of
processing activities.

## Switch it on

1. Fill in the tab **Outlook** and save, with **Write Absences to Outlook** still off.
2. **Outlook → Test Access** with a mailbox in the group: access. With one outside: no access. If
   the second one works, the permission was given in Entra after all.
3. **Outlook → Preview** lists what would be written.
4. **Entries of the former leave tool stay in Outlook.** For every request in the preview that is
   in the calendar already, tick **Do Not Write to Outlook** on the request, or delete the old entry.
5. Pilot: put only one or two people into the group at first. For everybody else the entries fail
   with "access denied" and are written once they are in the group.
6. Tick **Write Absences to Outlook** and save. All approved requests from the start date on follow
   in the background.

Check with the first real mailbox, because no test covers it: a new entry, a cancelled request, an
entry deleted by hand and then changed in the DMS, and whether Teams shows the person as away.

## When something goes wrong

**Outlook → Written Entries** shows every entry with its status and the last error. A failed entry
is tried again every hour for a day, then every night. **Report Problems To** gets one message after
three failed attempts. A problem at Microsoft never blocks an approval.

| Error | Usual reason |
| --- | --- |
| Sign-in at Microsoft failed: HTTP 401 | Secret expired or wrong |
| HTTP 403 (ErrorAccessDenied) | Mailbox not in the group, or the change is less than two hours old |
| HTTP 404 (MailboxNotEnabledForRESTAPI, ErrorInvalidUser) | No licence, or the User ID is not the sign-in name |

## Copies of the site

A copy brings the switch, the secret and the noted entries along. It writes nothing: the switch
counts only on the site it was turned on for (**Active on Site**), and every entry can be changed
only by the site that wrote it. Saving the settings on a copy turns the switch off there.

After a real rename of the site, set `site` on the Outlook Calendar Entries to the new name before
Outlook is turned on again. Otherwise every entry is written a second time.

## Code

`blocks.py` decides what belongs in the calendar, `sync.py` compares it with what was written,
`graph.py` talks to Microsoft, `api.py` holds the buttons.
