# Connect Google with a client of your own

Keryx signs in to Google through an OAuth client, and that client is always your own.
Google's API Terms say "Developer credentials may not be embedded in open source projects"
(<https://developers.google.com/terms>, section 4(b)), so an open-source app like Keryx
cannot ship a shared one. You make yours once, in a Google Cloud project that is yours, and
every Google sign-in after that uses it.

There are two ways to make it, and the account you will sign in to Keryx with decides
which:

- **A personal Google account (Gmail or your own domain)** (recommended): Personal mode,
  below.
- **A work or school account, such as a university's**: a published app, further down.
  You will also need a personal Google account, to make the app.

Not sure? Pick the first. If Google won't let that account create a project, use the
second. `keryx auth login google` (and `keryx setup`) asks this first, then shows only
that way's steps and asks for the file Google downloads.

If you made a client with an earlier version of this guide, it still works, but its
project may have only the Gmail and Calendar APIs turned on. Turn on the rest in one
click (step 2 of the published app), or the Drive, Docs, Sheets and Slides tools will
answer that their API is not enabled.

## Personal mode

Google makes a client that only you can use, with nothing to review. A Personal mode app
needs no verification, shows no "unverified app" screen, has no cap on users, and its
sign-in does not expire after seven days. Two things to know first: only the Google account
that creates it can sign in with it, and a project made this way stays Personal. So open
the page signed in as the account Keryx will use. If Google later says the client is
"restricted to personal use only" (`client_user_mismatch`), it was made by a different
account: run `keryx auth login google` again and pick the second way.

1. **Open Google's setup page**, signed in as the account Keryx should act as:
   <https://console.cloud.google.com/auth/overview/personal?apis=ws,wsmcp,tasksmcp&clientType=desktop&isAgent=true>
2. **Create a new project** when it offers one, rather than picking a project already
   used for something else.
3. **Check the client.** Give it any name. The application type is **Desktop app**, and
   **Use this client for an AI-powered agent** is ticked. The link sets both.
4. **Agree and continue.** Tick the box to agree to the Google API Services User Data
   Policy, then choose **Continue**. Google turns on the Google Workspace APIs in the
   project and creates the client.
5. **Keep it now.** Choose **Download JSON** if it is offered, or copy the **Client ID**
   and the **Client Secret**. Once you leave that page, Google does not show the secret
   again.
6. **Hand it to Keryx.** When Keryx asks, give the path of the file, or the Client ID, and
   then the Client Secret, which is asked for hidden. Enter takes the newest
   `client_secret_*.json` in your Downloads folder, and a folder takes the newest one in
   it. If you downloaded the file on another machine, copy it to this one first, or type
   `paste` and paste what is in it, hidden (in `keryx setup`, on one line). Keryx checks it, signs in with
   it, and only once that works saves it as `~/.config/keryx/google_client_secret.json`,
   readable by you alone; you may then delete the download. A Client ID or secret Google
   does not take is thrown away, so running the command again asks for the client again.
   If the sign-in stops for any other reason, the client is kept, and the next time Enter
   takes it. `skip` leaves it for later.

These steps follow Google's own:
<https://developers.google.com/workspace/guides/configure-mcp-servers>.

If Google says it could not turn an API on, or an agent later reports that one is not
enabled, turn them on yourself with the link in step 2 below.

## A published app

For a work or school account, such as a university's, which often can't create a Google
Cloud project. Personal mode admits only the account that made the app, so make the app
with a personal Google account and sign in to it with the work or school account Keryx
will use. The app is **published**: left in Testing, every sign-in
ends after seven days. Published and unverified, Google shows one warning when you sign
in, and allows up to 100 accounts, which one owner never reaches.

1. **Create a new project**, in a browser signed in to the personal account:
   <https://console.cloud.google.com/projectcreate>. Call it "Keryx", or anything you will
   recognise. Not a project Google's Personal mode page made or offered: a Personal mode
   project can never be published or opened to another account.
2. **Turn on the six APIs** Keryx uses, in one click, with that project selected at the
   top of the page:
   <https://console.cloud.google.com/flows/enableapi?apiid=gmail.googleapis.com,calendar-json.googleapis.com,drive.googleapis.com,docs.googleapis.com,sheets.googleapis.com,slides.googleapis.com>
3. **Set up the app.** Open Google Auth Platform (<https://console.cloud.google.com/auth/overview>)
   and choose **Get started**: any app name, your email for support, Audience
   **External** (not Personal), a contact email, then agree to the Google API Services User Data Policy
   and choose **Create**.
4. **Publish it**, still as the personal account. Under **Audience**
   (<https://console.cloud.google.com/auth/audience>), choose **Publish app** and confirm,
   so that it is **In production**. Nothing is sent to Google for review, the "unverified
   app" warning stays, and no test users are needed. Without this, every sign-in ends
   after seven days.
5. **Make the client** (<https://console.cloud.google.com/auth/clients/create>):
   **Desktop app**, any name, **Create**, then **Download JSON**, or copy the Client ID and
   the Client Secret: Google shows the secret only once.
6. **Hand it to Keryx**, as in step 6 of Personal mode, then sign in with the work or
   school account. Google says it hasn't verified the app: choose **Advanced**, then
   **Go to** your app's name.

## If your organization blocks the app

A work or school account's administrators can block apps they have not approved. Google
then shows its own page (an error such as `admin_policy_enforced`, or "Access blocked")
and never sends your browser back to Keryx, so the sign-in waits until you stop it. Only
those administrators can allow the app, through their admin console's settings for
third-party apps, and nothing on this machine can get past it. Gmail and reading Drive are
restricted scopes, which organizations often hold back first.

Without a terminal to answer at (a coding agent setting Keryx up, say), make the client
by one of the two ways above and give the file on the command line instead:
`keryx auth login google --client-file <that file>`.
