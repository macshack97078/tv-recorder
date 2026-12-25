# Drittanbieter-Hinweise

tv-recorder enthält Teile aus dem folgenden Projekt. Dessen Lizenz verlangt, dass der Copyright-Vermerk und der Lizenztext mitgeliefert werden.

## MacTV

- Projekt: [MacTV](https://github.com/noestreich/mactv) von Nicolas Oestreich
- Übernommen: die Liste der Sender mit ihren Stream-Adressen (`tvrecorder/channels.py`, `DEFAULT_CHANNELS`, ohne Bibel TV), das Verfahren, mit dem die aktuelle ZDF-Stream-Adresse über die ZDF-API ermittelt wird (`tvrecorder/channels.py`, `resolve_zdf`), und das Senderverzeichnis mit iptv-org-Liste, M3U-Parser, Filtern und Hinweistext (`tvrecorder/directory.py`, Seite „Sender“ der Weboberfläche). Der Code wurde dafür von Swift nach Python und JavaScript übertragen.
- Lizenz: MIT

```
MIT License

Copyright (c) 2026 Nicolas Oestreich

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
