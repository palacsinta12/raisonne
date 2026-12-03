from raisonne.images import commons


def _page(title, width=4000):
    return {"title": title, "imageinfo": [{
        "url": "https://upload.wikimedia.org/x/" + title[5:], "width": width, "height": 3000,
        "mime": "image/jpeg", "descriptionurl": "https://commons.wikimedia.org/wiki/" + title,
        "extmetadata": {"LicenseShortName": {"value": "Public domain"}}}]}


def test_short_inventory_numbers_are_not_searched():
    class NoNetwork:
        def get_json(self, *a, **k):
            raise AssertionError("must not search")
    assert commons.search_by_inventory(NoNetwork(), "25", "Ramon Casas") == []
    assert commons.distinctive_inventory("004640-000")


def test_artist_surname_must_be_a_whole_word_accents_ignored():
    assert commons.names_artist("File:Joaquim Mir - The Jewel - Google Art Project.jpg", "Joaquim Mir")
    assert commons.names_artist("File:Mir 2 MNCARS.jpg", "Joaquim Mir")
    assert commons.names_artist("File:Jardi by Santiago Rusinol.jpg", "Santiago Rusiñol")
    assert not commons.names_artist("File:Joan Miró - Mirror.jpg", "Joaquim Mir")
    assert not commons.names_artist("File:Wallfahrtskirche Maria-Trost.JPG", "Joaquim Mir")


def test_unrelated_hits_dropped_and_license_kept_verbatim():
    resp = {"query": {"pages": {
        "1": _page("File:Joaquim Mir - The Jewel - Google Art Project.jpg"),
        "2": _page("File:Der Bote aus dem Riesen-Gebirge.jpg"),
    }}}
    imgs = commons.parse_search(resp, "010892-000", "Joaquim Mir")
    assert [i.width_px for i in imgs] == [4000]
    assert imgs[0].license_text == "Public domain"
    assert imgs[0].via == "commons search: inventory 010892-000"


def test_commons_author_and_credit_are_kept_as_plain_text_and_filled_on_known_images():
    from raisonne.images import commons
    from raisonne.model import Image, Work
    page = {"title": "File:A.jpg", "imageinfo": [{"url": "https://upload.wikimedia.org/a/A.jpg", "mime": "image/jpeg",
            "width": 10, "height": 10, "descriptionurl": "https://commons.wikimedia.org/wiki/File:A.jpg",
            "extmetadata": {"Artist": {"value": '<a href="//commons.wikimedia.org/wiki/User:X">Jane &amp; Co</a>'},
                            "Credit": {"value": "<span>Own work</span>"}}}]}
    img = commons.page_image(page, "test")
    assert (img.author, img.credit) == ("Jane & Co", "Own work")
    w = Work(id="w", images=[Image(url=img.url, kind="commons")])
    assert not w.add_image(img) and w.images[0].author == "Jane & Co"
