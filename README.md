# NextDNS Parental Control Maubot Plugin

Supported commands:
- `on`: Enable parental controls for the specified profile and categories.
- `off`: Disable parental controls for the specified profile and categories.
- `status`: Check the current status of parental controls for the specified profile.

The plugin uses the NextDNS API to manage parental control categories for a given profile.

The plugin's texts can be customized and/or translated in the config - Maubot works good even with non-Latin characters.

NOTE: I'm not a Python developer, so the code is _very_ messy for sure, feel free to contribute improvements!

## Scheduling

You can optionally schedule the automatic enabling/disabling of parental controls using the following synax (assuming default config):


**Enable for 3 hours, then automatically disable:**
```
!nextdns-parental-control on 3h
```

**Disable for 1 week, then automatically enable:**
```
!nextdns-parental-control off 1w
```
