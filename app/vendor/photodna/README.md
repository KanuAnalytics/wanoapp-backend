# Microsoft PhotoDNA Edge Hash Generation (SDK 1.05.009)

Used by `app/services/abuse_hash.py` to make PhotoDNA Edge Hashes of chat
photos on our server; only the hash (about 1 KB) goes to Microsoft's
MatchHash service, never the photo.

- `python/PhotoDna/` — Microsoft's Python wrapper, unchanged from the SDK.
- `clientlibrary/libEdgeHashGenerator.so.1.05` — Microsoft's Linux x64
  library. It is copied here from the SDK zip by the release script on
  Eilmer's Mac (`wano-backend-photodna.sh`), checked against Microsoft's
  published SHA-256. Claude (the AI assistant that wrote this code) never
  opens or reads it, as Microsoft's "Using AI agents with PhotoDNA" notice
  requires; keep it that way for any AI tool working in this repository.

Use is covered by Microsoft's PhotoDNA Cloud Service terms of use and SDK
license agreement (see the PhotoDNA console, Profile page).
