# Publishing Events and Archive

Main builds the Events runtime once. The publisher reserves a Git patch tag on
the package line and writes the version to GHCR runtime-test and runtime and
to the controlplane-events repository in ACR. Historical test tags occupy
patch numbers. The Archive job copies the same GHCR runtime tag into the
archive repository using its separate Azure identity. Both jobs advance
latest only for the current main revision. Neither needs a previous run or a
digest comparison. Infra selects version tags independently.



Set `ACR_NAME` as a GitHub Actions repository variable
before publishing. Use the registry name alone, without `.azurecr.io` or an image
path. Publication stops if the name is missing or malformed. Both TEST and archive publication use this variable.
