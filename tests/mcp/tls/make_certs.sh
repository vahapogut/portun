#!/bin/sh
# Makes the TLS files of the HTTP tests (ADR-0087). For tests only: these keys protect
# nothing. Run it in this folder to make them again; the certificates last 100 years.
set -eu
days=36500
cat > ca.cnf <<'CNF'
[req]
distinguished_name = dn
x509_extensions = ca
prompt = no
[dn]
CN = Portun Test CA
[ca]
basicConstraints = critical, CA:TRUE
keyUsage = critical, keyCertSign, cRLSign
subjectKeyIdentifier = hash
CNF
openssl req -x509 -new -newkey rsa:2048 -nodes -sha256 -days "$days" \
    -config ca.cnf -keyout ca.key -out ca.crt
leaf() {
    name=$1
    names=$2
    cat > "$name.cnf" <<CNF
[req]
distinguished_name = dn
prompt = no
[dn]
CN = $name
[leaf]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
subjectAltName = $names
CNF
}
leaf server "IP:127.0.0.1, IP:::1, DNS:localhost, DNS:mcp.test"
openssl req -new -newkey rsa:2048 -nodes -sha256 -config server.cnf -keyout server.key -out server.csr
openssl x509 -req -sha256 -days "$days" -in server.csr -CA ca.crt -CAkey ca.key -set_serial 2 \
    -extfile server.cnf -extensions leaf -out server.crt
leaf other "DNS:other.test"
openssl req -new -newkey rsa:2048 -nodes -sha256 -config other.cnf -keyout other.key -out other.csr
openssl x509 -req -sha256 -days "$days" -in other.csr -CA ca.crt -CAkey ca.key -set_serial 3 \
    -extfile other.cnf -extensions leaf -out other.crt
leaf self "IP:127.0.0.1, DNS:localhost"
sed -i 's/authorityKeyIdentifier = keyid/authorityKeyIdentifier = keyid:always/' self.cnf
openssl req -x509 -new -newkey rsa:2048 -nodes -sha256 -days "$days" -config self.cnf \
    -extensions leaf -keyout self.key -out self.crt
rm -f ./*.cnf ./*.csr ./*.srl ca.key
