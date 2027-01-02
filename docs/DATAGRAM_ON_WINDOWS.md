# DataGram on a Windows office computer

One program, without Docker, Python or a database server. Use it to work with the real files of one company on a computer of that
company: what you put in stays on it, and the address opens on it only. For a server, or for several people at once, see
[DATAGRAM_OWN_COMPUTER.md](DATAGRAM_OWN_COMPUTER.md) and the [deployment guide](DATAGRAM_DEPLOYMENT_GUIDE.md).

## Get it

Every change in this repository builds the program on a Windows computer of GitHub and uses it there: start, sign in, load a file, back
up, restore. Open the newest successful [desktop run](https://github.com/mr-cri-spy/dragdata/actions/workflows/desktop.yml), signed in to
GitHub, and download **DataGram-for-Windows** at its end. It is kept for 14 days. There is no installer or public download yet.

To build it yourself, on Windows with Python 3.11 and Node 22: `npm ci` and `npm run build` in `frontend`, then
`pip install . pyinstaller` and `python scripts/build_desktop.py`. The program is then in `dist\DataGram`.

## Start

1. Extract all of the zip file to a folder, such as `Documents\DataGram`.
2. Open `DataGram.exe` in it. Windows may say that it does not know who made it, because the program is not signed. Go on only if you
   got the file from the page above or built it yourself: *More info*, then *Run anyway*.
3. Type your email address in the window. It shows a password once.
4. Your browser opens DataGram. Sign in, and choose a password of your own under *Password*.

Leave the window open while you use DataGram, and close it to stop. To go on another day, open `DataGram.exe` again.

## Read Tally directly

If TallyPrime runs on the same computer, DataGram can read its sales, orders, receipts and ledgers every hour or day, without an export:
see [Tally on the same computer](DATAGRAM_SOURCES.md#tally-on-the-same-computer). Not yet tried with a real TallyPrime.

## Load files from a folder

DataGram makes a folder `DataGram files` in your own folder, such as `C:\Users\asha\DataGram files`, and shows where when it starts. A CSV or Excel
file that you or another program leaves there can be [loaded by itself](DATAGRAM_SOURCES.md#files-in-a-folder-of-the-computer) within some seconds. If your other program always writes to the same place, use that:

```bat
DataGram.exe folder D:\Exports
```

Then close DataGram and start it again. Choose a folder with only such files in it, not a whole disk.

## Where the data is

In `%LOCALAPPDATA%\DataGram` of the person who is signed in to Windows: the database, the files and the keys. Another ordinary account
of that computer cannot read it, and an administrator of the computer can. It is not encrypted by DataGram, so turn on BitLocker.

What can leave the computer, and only when you turn it on, is listed [here](DATAGRAM_OWN_COMPUTER.md#what-leaves-the-computer).

## Back up, restore, a forgotten password

Open a command window in the folder of the program:

```bat
DataGram.exe backup D:\Backups
DataGram.exe restore D:\Backups\DataGram-2027-01-31-180000.zip
DataGram.exe password you@example.com
```

A backup can be made while DataGram is open. Only a file that is both added and deleted in the seconds of the backup can be
missing in it; close DataGram first to rule that out. **Whoever has the file has the data**, because it is not encrypted. Close DataGram before a
restore. What was there before is set aside in a folder named `before-...` beside the new data, until you delete it. A backup of this
program does not go into the Docker version, nor the other way round.

## Update and remove

To update, back up, close DataGram, and extract the new zip file in the place of the old folder. The data is elsewhere and stays.

To remove everything, close DataGram and delete the folder of the program and `%LOCALAPPDATA%\DataGram`. That cannot be undone. Your
backups stay where you put them.

## What it is not

- For one person at a time on one computer, and up to some 100,000 rows. It keeps its data in SQLite; the PostgreSQL of the Docker
  version is for more.
- Used by a script on GitHub's Windows Server so far, not yet by a person on an office computer with Windows 10 or 11, nor by a company.
