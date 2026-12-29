# Easy TV Cast

Shows things from your Windows computer on your TV: whatever is on your screen, or your own videos, music and photos. It has big buttons and plain words, and it works with Chromecast, Google TV, Android TV and Roku.

## [Download Easy TV Cast](https://github.com/MICHAELDIETZELPGR/EasyTVCast/raw/main/EasyTVCastSetup.exe)

Click the line above. If your browser warns that the file isn't commonly downloaded, choose **Keep**.

## Installing it

1. Open the file you downloaded, **EasyTVCastSetup**.
2. If a blue box says **Windows protected your PC**, press **More info**, then **Run anyway**. It appears because this is a small home-made app that Microsoft doesn't know.
3. Press **Install**.
4. When Windows asks "Do you want to allow this app to make changes?", choose **Yes**. This lets your TV connect to your computer.

That's all. There is now an **Easy TV Cast** picture on your desktop.

## Using it

1. Turn on your TV.
2. Double-click **Easy TV Cast** on the desktop.
3. Wait until it says **Ready** and the name of your TV.
4. Press one of the big buttons:
   - **Today's games**: scores, times and channels for the major US leagues, college sports and the Premier League. Games open on the computer, and some channels need a subscription.
   - **Bird cameras**: live birds from around the world.
   - **Show my computer on the TV**: the TV shows whatever is on your screen.
   - **Play a video, music or photos**: choose files saved on your computer.
   - **Websites**: type an address and press **Save as favorite** to keep it. Each favorite can be opened on the computer, shown on the TV or searched for links. Links to known scam and virus sites are blocked, but no filter catches everything.
5. Press the big red **Stop** button when you've finished.

The TV runs several seconds behind the computer. That's normal.

If you close the window while something is on the TV, it keeps playing. Double-click the desktop picture again to get the Stop button back.

## If something goes wrong

| What you see | What to do |
|---|---|
| It can't find the TV | Turn the TV off and on, wait a minute, then press **Look again**. The computer and TV must use the same Wi-Fi. Turn off any VPN. |
| The TV stays blank | Run the setup file again and choose **Yes** when Windows asks. |
| Netflix is a black picture | Netflix and similar services block this. Use their app on the TV. |
| Sound comes from both the TV and the computer | Turn the computer's sound down. |
| "Getting it ready" takes a long time | Some videos must be converted first. Long ones can take many minutes. |

**Roku TVs only:** Roku can't open web pages by itself, so open the page on the computer and use **Show my computer on the TV**. For everything else, add the free **Media Assistant** channel on the Roku. Then go to Settings > System > Advanced system settings > Control by mobile apps > Network access, and choose **Enabled**.

## Removing it

Open Windows **Settings > Apps > Installed apps**, find **Easy TV Cast** and choose **Uninstall**. Your own files aren't touched.

## For helpers

- **Needs:** 64-bit Windows 10 or 11. Python is included.
- **Installs to:** `%LOCALAPPDATA%\Programs\EasyTVCast`, for the current person only.
- **Firewall:** setup adds one incoming rule, for this app only, that accepts connections only from the same local network. That includes networks Windows marks as Public. Uninstalling removes it.
- **Websites page:** site names are checked with Cloudflare's malware and phishing filter. Pages sent to a Chromecast are opened by DashCast, a free public cast app, which sees the address.
- **Today's games:** comes from ESPN's public scoreboard feed. It isn't an official service for apps, so it could change or stop.
- **Privacy:** there are no accounts and no tracking. While something is showing, other devices on the network could fetch that one item, but only if they know its random address.
- **Logs:** `app-log.txt`, `screen-log.txt` and `web-log.txt` in the `logs` folder where it's installed.
- **Build:** run `powershell -ExecutionPolicy Bypass -File build.ps1`. The setup file appears in `dist`. Copy it over `EasyTVCastSetup.exe` to update the download.
- **Test:** run `python tests\test_app.py` with the packages in `requirements.txt` installed.
- **Other people's software:** see `THIRD-PARTY-NOTICES.txt`.
