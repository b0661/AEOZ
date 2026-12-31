**Unsupported CPU instructions at startup.** When NumPy reports a CPU baseline mismatch, AEOZ now
prints guidance to check the virtual CPU model and links to the AEOZ installation guide. This gives
users a useful message when the application exits before logging is initialized
([Akkudoktor-EOS/EOS#1982](https://github.com/Akkudoktor-EOS/EOS/issues/1982)).
