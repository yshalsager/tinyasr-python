# Synthetic Arabic test fixture

`arabic.wav` contains the passage below, synthesized by eSpeak NG 1.51. No third-party recordings or voices from a hosted service are used. The output fixture is distributed with this project under GPL-3.0-or-later.

```sh
espeak-ng -v ar -a 160 -s 175 -w arabic.wav 'السلام عليكم ورحمة الله وبركاته. أهلا وسهلا بكم في هذا اللقاء. أهلا بكم جميعا. بسم الله الرحمن الرحيم.'
```

The tests check that it produces speech with timestamps, not that it matches a fixed transcript or that it measures real-world accuracy.
