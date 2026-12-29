# Miles Man newsletter sender

Every 15 minutes, GitHub checks https://themilesman.com/category/newsletter/feed/.
A post in the "Newsletter" category that is 15 minutes to 24 hours old is emailed
to the Miles Man audience with `template.html`, once. GitHub's schedules can run
late, so allow 30 minutes or more.

Nothing is sent until the `SEND_MODE` variable below is set to `send`.

Each picture appears once in an email, even if the post holds two copies of it
under different names or sizes.

## Setup

1. Create a GitHub repository, for example `milesman-newsletter-sender`, and push
   this folder to it. Public keeps the runs free; this schedule would exceed the
   free minutes of a private repository. No keys or subscriber addresses are in the
   files; the sender address (your business email) is.
2. In Mailchimp: profile menu > Account & billing > Extras > API keys > create a key.
3. In the repository: Settings > Secrets and variables > Actions > Secrets, add
   - `MAILCHIMP_API_KEY`: the key from step 2
   - `TEST_EMAIL`: your own address

## Test, in this order (Actions > Send newsletter > Run workflow)

To try it before any post is in the category, put
`https://themilesman.com/feed/` in the feed box.

1. `dry-run`: reads the feed only.
2. `draft`: creates a campaign called "AutoSend DRAFT ..." in Mailchimp. Open and check it.
3. `test`: emails one copy to `TEST_EMAIL`.

Delete the DRAFT and TEST campaigns before repeating a step for the same post.

## Go live

Settings > Secrets and variables > Actions > Variables: add `SEND_MODE` = `send`.
To stop, delete the variable or disable the workflow.

## Everyday use

Publish a post with the "Newsletter" category ticked and Jetpack email off.
Do not also start the Mailchimp RSS draft, or people get every post twice.

- Changes to the Mailchimp "Newsletter RSS" template have no effect here; edit `template.html`.
- If a run fails, GitHub emails you. A post older than 24 hours is no longer picked up.
- GitHub turns off schedules in a public repository after 60 days with no activity
  in it. It emails first; re-enable it under Actions.
