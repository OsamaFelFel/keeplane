# The upgrade check of the app's certificate and the gateway's CA

`test_link_check.py`. `check_gateway_store` runs it when the chart gives it the files.

| Case | Given | Expected |
| --- | --- | --- |
| LC-01 | A certificate the CA signed, and no key | Passes, also with a second CA beside it |
| LC-02 | Another CA, also one with the same subject name | Refused with the fault and the repair |
| LC-03 | A certificate without the name the gateway asks for | Refused |
| LC-04 | A certificate or CA near or past its end | An expired or not yet valid certificate is refused; the CA's end only warns |
| LC-05 | An unreadable certificate or CA | Refused |
| LC-06 | The kind trial's certificates for the link (`kind_protected.py link`) | Private from the start; only the certificate and its key go to the Secret; the CA is kept |
| LC-07 | The certificates the guide's own commands make, and the same CA without `keyUsage` | Pass the upgrade check and the admin view's check; without `keyUsage` the upgrade check warns that the view will show an error |
