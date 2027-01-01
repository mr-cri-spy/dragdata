# DataGram on your own computer

Use this when the files of a company must not leave it. Everything runs on one computer: the app, the database and the files. Nobody
else has an account on it, and the address works on that computer only.

On a Windows office computer, [one program without Docker](DATAGRAM_ON_WINDOWS.md) is easier.

You need [Docker](https://docs.docker.com/get-started/get-docker/) with Compose 2.24 or newer (Docker Desktop has it), about 4 GB of
free disk space, and the internet for the first start. Docker Desktop asks larger companies for a paid plan; Docker Engine on Linux does not.

## Start

```bash
git clone https://github.com/mr-cri-spy/dragdata.git
cd dragdata
docker compose -f compose.datagram.yml up -d --build --wait
```

The first start builds the app and takes some minutes. Then make your account:

```bash
docker compose -f compose.datagram.yml exec app python -m dragdata.datagram.own_computer password you@example.com
```

It prints a password once. Open <http://localhost:8765>, sign in with it and choose your own under *Password*. The same command gives a
new password to somebody who forgot theirs, and ends every sign-in with the old one. Whoever may use Docker on that computer can run
it, and can read the data too, so give that right to few people.

DataGram starts again by itself when the computer does, as long as Docker does. Is the address taken by another program? Put
`DATAGRAM_PORT=8800` in a file named `.env` beside `compose.datagram.yml`.

## What leaves the computer

Nothing that you put in, unless you set it up to. DataGram has no statistics and no update check, and its pages load nothing from
other sites. (The list of API calls at `/docs`, for developers, fetches its look from one.) These go out when you turn them on, and only then:

- a scheduled pull from a database, a web address, a shared sheet or a bucket, and results that you send to another system;
- an AI model, when an administrator saves a key: the questions and the rows it needs go to that company;
- email, when you name a mail server.

Names of settings are in the [deployment guide](DATAGRAM_DEPLOYMENT_GUIDE.md). Put them in a file named `datagram.env` beside
`compose.datagram.yml`, which git leaves out, and run the start command again. The database
and the keys are always those that DataGram made, because a backup holds these.

## Back up

```bash
mkdir -p backups
docker compose -f compose.datagram.yml run --rm backup
```

This makes one file in the folder `backups`, while DataGram goes on. Only a file that is both added and deleted in the seconds of the backup can be
missing in it; stop DataGram first to rule that out. It holds the database, all files, and the keys that open saved
passwords of other systems. **It is not encrypted: whoever has the file has the data.** Keep it where you would keep the originals, and
a copy on another disk. Nothing makes backups by itself; a daily task of the computer can run the command.

## Restore

On the same computer or an empty new one, after the start command, and with the file in the folder `backups`:

```bash
docker compose -f compose.datagram.yml stop app
docker compose -f compose.datagram.yml run --rm restore datagram-2027-01-31-180000.tar
docker compose -f compose.datagram.yml up -d --wait
```

Accounts, passwords and everything else are as they were at that time. The backup is read in full before anything changes places. What
was there before is set aside on the same computer, not erased: it takes up space and is still data, until you remove DataGram.

## Update

Back up first, then:

```bash
git pull
docker compose -f compose.datagram.yml up -d --build --wait
```

The database is brought up to date at the start. An older DataGram may not understand what a newer
one saved, so to go back, restore the backup.

## Remove everything

```bash
docker compose -f compose.datagram.yml down -v
```

This erases the database, the files and the keys at once and cannot be undone. Your backups stay in `backups`; delete them yourself.

## What it is not

- One computer, without a second that takes over. When it is off, DataGram is off.
- Not for an office network as it stands: the address is plain `http` and opens on that computer only. For several people, run it on a
  server behind `https` as in the [deployment guide](DATAGRAM_DEPLOYMENT_GUIDE.md).
- The disk is as safe as the computer. Turn on its disk encryption (BitLocker, FileVault or LUKS).
- Tried on Linux with Docker 29, and on every change in CI, each time with a backup that an empty second copy takes over. Not yet tried
  on Windows or a Mac, nor by a company.
