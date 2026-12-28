# Phone calls: a tunnel to this machine

Twilio has to reach this machine over HTTPS. A tunnel gives it a public hostname without
opening a port.

**Linux — Cloudflare Tunnel** (needs a domain on Cloudflare):

```bash
cloudflared tunnel login                              # opens a browser once
cloudflared tunnel create keryx
cloudflared tunnel route dns keryx keryx.example.com   # your own hostname
```

`keryx service install` then runs the tunnel beside Keryx (in a clone, `scripts/dev.sh`
runs both in the foreground). Install `cloudflared` from
<https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/>.

**macOS — ngrok**, whose free account comes with a domain of its own: `brew install ngrok`,
save the token from <https://dashboard.ngrok.com/get-started/your-authtoken> with
`keryx phone tunnel --authtoken-stdin`, and copy your domain from
<https://dashboard.ngrok.com/domains>. `keryx service install` runs it for you. The free
account is good for 1 GB and 20,000 requests a month.

Either way, the hostname you give below is `PUBLIC_HOST`: just the name, with no
`https://` and no path.
