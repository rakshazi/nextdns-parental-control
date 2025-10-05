build:
	@-rm -f me.rakshazi.nextdns-parental-control.mbc
	zip -j me.rakshazi.nextdns-parental-control.mbc base-config.yaml LICENSE README.md maubot.yaml nextdns-parental-control.py
