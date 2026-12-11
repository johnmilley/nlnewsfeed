# the scoff

a good feed of NL news

https://johnmilley.github.io/nlnewsfeed/

## Build

```bash
git clone https://github.com/johnmilley/nlnewsfeed.git
cd nlnewsfeed
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python build.py
cd output && python -m http.server 8000
```

Open http://localhost:8000.

## License

Code: MIT. News outlet logos and article data belong to their owners.
