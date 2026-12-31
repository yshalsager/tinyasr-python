# Synthetic speech test fixtures

`arabic.wav` and `english.wav` contain the passages below, synthesized by eSpeak NG 1.51. No third-party recordings or voices from a hosted service are used. The output fixtures are distributed with this project under GPL-3.0-or-later.

```sh
espeak-ng -v ar -a 160 -s 175 -w arabic.wav 'السلام عليكم ورحمة الله وبركاته. أهلا وسهلا بكم في هذا اللقاء. أهلا بكم جميعا. بسم الله الرحمن الرحيم.'
espeak-ng -v en-us -a 160 -s 150 -w english.wav 'Good morning everyone. Today we are going to talk about the history of our city and the people who live in it.'
```

The tests check that they produce speech with timestamps and that English is detected, not that they match a fixed transcript or that they measure real-world accuracy.
