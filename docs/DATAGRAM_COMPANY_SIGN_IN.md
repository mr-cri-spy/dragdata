# Signing in with a company account

People can sign in with the account they already have at work, through OpenID Connect, and the groups they are in there
decide what they get here. When someone leaves the group, they lose the workspace.

## For the administrator of the server

Register DataGram in the directory as a web application with this redirect address:
`https://<your DataGram address>/api/dg/auth/directory/callback`. Then set:

| Variable | Value |
|---|---|
| `DATAGRAM_OIDC_ISSUER` | the directory's issuer address, see below. Nothing is switched on without it |
| `DATAGRAM_OIDC_CLIENT_ID`, `DATAGRAM_OIDC_CLIENT_SECRET` | from the registration |
| `DATAGRAM_OIDC_DOMAINS` | the email domains of your company, such as `example.com,example.in`. Other accounts are refused |
| `DATAGRAM_PUBLIC_URL` | the address people open (on Render it is known already) |
| `DATAGRAM_OIDC_NAME` | what the button says after "Sign in with". Default: `your company account` |
| `DATAGRAM_OIDC_SCOPES` | default `openid email profile` |
| `DATAGRAM_OIDC_GROUPS_CLAIM` | the claim that lists the groups. Default `groups` |
| `DATAGRAM_OIDC_TRUST_EMAIL` | `true` if only your company can give an account its email address, see "Accounts" |
| `DATAGRAM_OIDC_ONLY` | `true` to let only administrators of the server use a password. Self sign-up is closed too |

The directory has to send the groups. By product:

- **Microsoft Entra ID.** The issuer is `https://login.microsoftonline.com/<tenant id>/v2.0`. Add a groups claim to the ID
  token, best only for [groups assigned to the application](https://learn.microsoft.com/en-us/entra/identity/hybrid/connect/how-to-connect-fed-group-claims),
  because someone in too many groups gets a token without any, and DataGram then refuses the sign-in instead of guessing.
  Entra sends each group's Object ID, so a rule needs that ID.
- **Okta.** The issuer is `https://<your company>.okta.com`. Add a
  [groups claim](https://developer.okta.com/docs/guides/customize-tokens-groups-claim/main) with a filter for the groups
  you want, and the scope `groups` in `DATAGRAM_OIDC_SCOPES` if your setup asks for it.
- **Keycloak** (free, runs on your own server). The issuer is `https://<host>/realms/<realm>`. Add a Group Membership mapper
  with the claim name `groups`.
- **Google.** The issuer is `https://accounts.google.com`. Google sends no groups. People can sign in, but only if an owner
  added their account by hand before.

## For the owner of a workspace

Administration, Company directory, New rule. A rule says: people in this directory group are viewers or editors here, see
everything or [what a group of limited members sees](DATAGRAM_ROW_LIMITS.md), and hold these
[security labels](DATAGRAM_LABELS.md).

- For someone in several groups, the first rule in the list decides the role and what they see. Labels add up.
- A saved rule works at once for everyone who has signed in before.
- **A change in the directory counts from the next sign-in.** A session lasts at most 12 hours. To take someone out sooner,
  let an administrator of the server switch the account off, under Administration, Accounts. That works at once.
- A rule never makes an owner. People an owner added by hand are left alone, also when they are in no group.
- Someone let in by a rule cannot be removed here, because the rule would let them in again. Change the rule or the directory.
- A limit that someone already has stays when a rule says "Everything", so nobody sees more by accident.
- A rule takes back the labels that a rule gave, and never one that an owner gave by hand.
  Someone who already holds a label through a rule cannot also be given it by hand. When that rule goes, the label goes,
  and an owner can then give it by hand.
- If the server is disconnected from the directory, the rules give nobody anything new. Deleting one still takes away what it gave.
- Every change made by a rule is in the audit log, "by company directory".

`GET` and `PUT /api/dg/workspaces/{ws}/directory`, for owners.

## Accounts

An account is known by the directory's own id for it, never by the email, because an email can change hands. On a first visit
DataGram makes the account, but only if a rule gives it a workspace.

If there is already a DataGram account with the same email, the two are connected only when the directory says that
the email is verified. Entra does not say so. Set `DATAGRAM_OIDC_TRUST_EMAIL=true` there, if only your own administrators can
set email addresses. Otherwise the person is told to ask an administrator.

## Limits

- One directory for each server.
- Groups are read at sign-in. There is no SCIM, so the directory cannot push a change.
- Tested with a small OpenID Connect provider of our own, not yet with a real company directory.

## How it is built

`directory.py`: authorization code with PKCE, and a signed cookie that ties the answer to the browser that asked. The ID token
comes from the token endpoint over TLS. The directory's tokens are used once and never stored.
