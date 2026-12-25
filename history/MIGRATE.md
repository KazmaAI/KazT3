# Bring your list into KazT3

Use a disposable local clone with non-sensitive files. The example project and the working list are outside this repository. The [template](../templates/tasks.csv) contains three **draft** examples. The [worked example](../examples/list.csv) shows eligible tasks, a decision and a dependency.

## Import without overwriting

1. Open `kazt3.cmd gui`. Choose **Migrate…**, select a source and give the new CSV a different, unused filename. The importer rejects source reuse and existing destinations.
2. Choose **No** for a local import. Choose **Yes** for suggestions from Luna. Assisted import sends task IDs and titles through a dedicated T3 thread. In plain text the title may be the entire line. Remove confidential content before choosing Yes. Only kind, value and effort can come from the model.
3. Choose whether to connect the new list. You can use **Browse** beside Task list and **Save** to switch back. The old file stays intact. Import never dispatches the new list.
4. Double-click each draft to review the title, kind and order. Supply the file, criteria, check, impact and any dependencies. Convert completed items to done. Leave unknowns as drafts or decisions. Save only fully specified tasks as ready.
5. Check the selected project, pair and budget. **Run until blocked** is the separate live action. **Pause** requests cancellation and blocks new starts. **Resume** clears pause without starting anything.

You can also use PowerShell from the KazT3 directory.

```powershell
.\kazt3.cmd migrate "D:\Notes\old.md" "D:\Notes\draft.csv"
.\kazt3.cmd migrate "D:\Notes\old.csv" "D:\Notes\suggested.csv" --assist
.\kazt3.cmd use --list "D:\Notes\draft.csv"
.\kazt3.cmd status
```

Markdown and text use one task per non-empty line excluding headings. Bullets and checkboxes are removed from titles. Break multiline descriptions into separate rows first or convert to CSV. CSV requires a title, task, name or summary column. The original line or serialized CSV row is retained in criteria for review. The importer does not infer completion, owners or dependencies. Check for duplicate rows. A spreadsheet formula prefix is escaped in imported titles and notes. Use UTF-8. Limits are 200 KB and 400 tasks per import, 25 short titles for assistance.

## Fields

Keep the header in the same order. Quote CSV values containing commas. Use a space between dependency IDs. Avoid reusing IDs across lists for the same project.

| Field | Meaning |
|---|---|
| id | Stable uppercase letter followed by up to 29 uppercase letters, numbers, hyphens or underscores. |
| title | Human-readable work name. |
| kind | fix or finish first, then new. A fix or finish cannot depend on new. |
| order | Lower integers first within a tier. Changing order alone does not rerun work. |
| rev | Start at 1. Raise only for a deliberate new assignment after reconciling previous work. |
| state | draft, ready, postponed, decision or done. Review, waiting, running and unresolved are derived from evidence. Mark done only after confirming the intended result. |
| file | One tracked, regular UTF-8 text file under the clone. Use forward slashes and simple names ending in .json, .md or .txt. Limit the original to 2,500 bytes and the proposal to 3,000. |
| criteria | Plain language change and what must stay the same. |
| expect | Exact case-sensitive substring, or json:key=value with a top-level key and JSON value. The JSON check also compares every other value. Never a shell command. |
| depends | Blank or space-separated IDs that must be done. A review branch is still pending. |
| audit | yes or no. JSON files always get the extra review. |
| value | Owner benefit, such as High, Medium or Low. |
| impact | Specific difference the user or project will see. |
| effort | Rough size, XS to XL. |

The editor validates the complete list before replacing it and saves an original copy under local KazT3 desk backups. **Edit list** opens the selected CSV in Notepad for bulk changes. Review drafts before connecting an outside list. Use a fresh draft filename for every import.

## What stays local

The list is the owner's plan. Each clone keeps execution receipts in its Git metadata. T3 receives the task's scope, acceptance criteria and file contents, plus findings for a repair. A worker cannot choose a command to run. Model inputs, local session files and receipts may contain private material. Keep them off public remotes. A shared Windows user is not an isolation boundary.
