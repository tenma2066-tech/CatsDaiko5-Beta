/* 語彙データ（追加C）: 英単語・英語の文（3列目ではなく2列目が意味） */
VOCAB_SOURCES.push({ id: 'english', name: 'えいたんご', icon: '🔤', grade: 3, en: true, data: `
ant|あり bat|こうもり beaver|ビーバー bull|おうし camel|らくだ cheetah|チーター chick|ひよこ chicken|にわとり crab|かに crocodile|ワニ
crow|からす dinosaur|きょうりゅう donkey|ろば eagle|わし goat|やぎ goose|がちょう gorilla|ゴリラ hamster|ハムスター hippo|かば jellyfish|くらげ
kangaroo|カンガルー kitten|こねこ ladybug|てんとうむし leopard|ひょう lizard|とかげ lobster|ロブスター octopus|たこ ostrich|だちょう otter|かわうそ ox|おうし
parrot|オウム peacock|くじゃく pigeon|はと polar_bear|ほっきょくぐま puppy|こいぬ raccoon|アライグマ reindeer|トナカイ rhino|サイ seal|あざらし sparrow|すずめ
spider|くも squid|いか squirrel|りす starfish|ひとで swan|はくちょう tortoise|りくがめ walrus|せいうち worm|みみず bee|はち beetle|かぶとむし
apricot|あんず avocado|アボカド blueberry|ブルーベリー broccoli|ブロッコリー cabbage|キャベツ celery|セロリ coconut|ココナッツ cucumber|きゅうり eggplant|なす garlic|にんにく
ginger|しょうが grapefruit|グレープフルーツ kiwi|キウイ lettuce|レタス lime|ライム mango|マンゴー mushroom|きのこ papaya|パパイヤ pear|なし pepper|こしょう
plum|すもも pumpkin|かぼちゃ radish|だいこん raspberry|ラズベリー spinach|ほうれんそう sweet_potato|さつまいも watermelon|すいか bean|まめ pea|えんどうまめ nut|木の実
bacon|ベーコン beef|ぎゅうにく butter|バター cereal|シリアル cheese|チーズ cream|クリーム curry|カレー donut|ドーナツ dumpling|ぎょうざ fried_chicken|からあげ
hamburger|ハンバーガー honey|はちみつ hot_dog|ホットドッグ jam|ジャム jelly|ゼリー noodles|めん omelet|オムレツ pancake|パンケーキ pasta|パスタ pie|パイ
pork|ぶたにく pudding|プリン ramen|ラーメン salt|しお sausage|ソーセージ spaghetti|スパゲッティ steak|ステーキ sugar|さとう sushi|すし toast|トースト
yogurt|ヨーグルト lunch|ひるごはん breakfast|あさごはん dinner|ゆうごはん snack|おやつ dessert|デザート menu|メニュー cup|カップ plate|さら fork|フォーク
knife|ナイフ spoon|スプーン chopsticks|はし bowl|おわん glass|コップ bottle|びん lunch_box|おべんとうばこ kitchen|だいどころ oven|オーブン pan|フライパン
bathroom|ふろば bedroom|しんしつ living_room|いま roof|やね wall|かべ floor|ゆか stairs|かいだん gate|もん fence|へい yard|にわ
sofa|ソファ curtain|カーテン lamp|ランプ mirror|かがみ pillow|まくら blanket|もうふ towel|タオル soap|せっけん toothbrush|はブラシ shower|シャワー
television|テレビ radio|ラジオ phone|でんわ camera|カメラ fan|せんぷうき refrigerator|れいぞうこ washing_machine|せんたくき vacuum|そうじき key|かぎ box|はこ
jacket|ジャケット coat|コート sweater|セーター pants|ズボン skirt|スカート dress|ドレス uniform|せいふく boots|ブーツ sandals|サンダル scarf|マフラー
gloves|てぶくろ watch|うでどけい glasses|めがね ribbon|リボン button|ボタン pocket|ポケット belt|ベルト tie|ネクタイ pajamas|パジャマ
crayon|クレヨン marker|マーカー glue|のり scissors|はさみ stapler|ホッチキス paper|かみ textbook|きょうかしょ dictionary|じしょ homework|しゅくだい test|テスト
classroom|きょうしつ gym|たいいくかん playground|うんどうじょう music_room|おんがくしつ nurse_office|ほけんしつ lunch_time|きゅうしょくのじかん recess|やすみじかん principal|こうちょうせんせい classmate|クラスメート lesson|じゅぎょう
social_studies|しゃかい physical_education|たいいく arts_and_crafts|ずこう home_economics|かていか moral_education|どうとく calligraphy|しょどう subject|きょうか schedule|よてい answer|こたえ question|しつもん
city|まち town|まち village|むら country|くに world|せかい street|みち road|どうろ bridge|はし corner|かど building|ビル
bank|ぎんこう bakery|パンや bookstore|ほんや flower_shop|はなや supermarket|スーパー restaurant|レストラン post_office|ゆうびんきょく police_station|けいさつしょ fire_station|しょうぼうしょ hospital_room|びょうしつ
temple|おてら shrine|じんじゃ castle_town|じょうかまち aquarium|すいぞくかん amusement_park|ゆうえんち stadium|スタジアム airport|くうこう harbor|みなと farm|のうじょう factory|こうじょう
beach|はまべ island|しま lake|みずうみ forest|もり desert|さばく hill|おか valley|たに waterfall|たき volcano|かざん cave|どうくつ
ocean|うみ（おおうみ） field|はら sunrise|ひので sunset|ひのいり sky_blue|そらいろ snowman|ゆきだるま thunder|かみなり storm|あらし fog|きり ice|こおり
cloudy|くもり sunny|はれ rainy|あめ snowy|ゆき windy|かぜがつよい warm|あたたかい cool_air|すずしいくうき weather|てんき season|きせつ temperature|おんど
doctor|いしゃ nurse|かんごし police_officer|けいさつかん firefighter|しょうぼうし farmer|のうか cook|コック baker|パンや pilot|パイロット singer|かしゅ dancer|ダンサー
artist|げいじゅつか scientist|かがくしゃ astronaut|うちゅうひこうし vet|じゅうい dentist|はいしゃ florist|はなや zookeeper|しいくいん writer|さっか actor|はいゆう soccer_player|サッカーせんしゅ
grandfather|おじいさん grandmother|おばあさん uncle|おじ aunt|おば cousin|いとこ parents|りょうしん son|むすこ daughter|むすめ child|こども people|ひとびと
red_pen|あかペン birthday|たんじょうび party|パーティー present|プレゼント card|カード letter|てがみ festival|おまつり holiday|やすみ vacation|やすみ trip|りょこう
idea|アイデア team|チーム goal|ゴール race|きょうそう prize|しょう champion|チャンピオン practice|れんしゅう match|しあい point|てん score|とくてん
always|いつも usually|たいてい sometimes|ときどき never|けっして often|よく now|いま here|ここ there|そこ soon|すぐ again|もういちど
first|さいしょ second|2ばんめ third|3ばんめ last|さいご next|つぎ before|まえ after|あと early|はやい late|おそい together|いっしょに
right|みぎ left|ひだり up|うえ down|した front|まえ back|うしろ inside|なか outside|そと near|ちかく far|とおく
brave|ゆうかんな kind|やさしい funny|おもしろい smart|かしこい quiet|しずか busy|いそがしい famous|ゆうめい strong|つよい weak|よわい young|わかい
clean|きれい dirty|きたない heavy|おもい light|かるい soft|やわらかい hard|かたい sweet|あまい sour|すっぱい bitter|にがい spicy|からい
excited|わくわく surprised|おどろいた scared|こわい proud|ほこらしい lonely|さびしい nervous|きんちょう friendly|なかよし wonderful|すばらしい great|すごい perfect|かんぺき
climb|のぼる fly|とぶ throw|なげる catch|つかまえる kick|ける hit|うつ push|おす pull|ひく carry|はこぶ draw|えをかく
paint|ぬる cut|きる build|たてる plant|うえる grow|そだつ wash|あらう clean_up|かたづける brush|みがく wake_up|おきる go_to_bed|ねる
buy|かう sell|うる give|あげる take|とる send|おくる bring|もってくる find|みつける lose|なくす win|かつ try|ためす
learn|まなぶ teach|おしえる know|しっている think|かんがえる remember|おぼえている forget|わすれる understand|わかる choose|えらぶ decide|きめる practice_hard|がんばってれんしゅうする
` });

VOCAB_SOURCES.push({ id: 'ensent', name: 'えいごの ぶん', icon: '💬', grade: 5, en: true, sep: 'line', data: `
I like cats.|わたしは ねこが すき。
I like music.|わたしは おんがくが すき。
I do not like spiders.|わたしは くもが すきでは ありません。
I have two brothers.|わたしには きょうだいが ふたり います。
I have a new bike.|わたしは あたらしい じてんしゃを もっています。
I am ten years old.|わたしは 10さいです。
I am from Japan.|わたしは にほん しゅっしんです。
I live in a small town.|わたしは ちいさな まちに すんでいます。
I get up at six.|わたしは 6じに おきます。
I go to bed at nine.|わたしは 9じに ねます。
I eat rice for breakfast.|あさごはんに ごはんを たべます。
I walk to school.|あるいて がっこうへ いきます。
I study English on Monday.|げつようびに えいごを べんきょうします。
I play the piano.|わたしは ピアノを ひきます。
I can ride a unicycle.|わたしは いちりんしゃに のれます。
I can run fast.|わたしは はやく はしれます。
I can jump high.|わたしは たかく とべます。
I want a new cap.|あたらしい ぼうしが ほしいです。
I want to see pandas.|パンダが みたいです。
I want to go to Hokkaido.|ほっかいどうに いきたいです。
I went to the beach.|わたしは うみへ いきました。
I enjoyed camping.|キャンプを たのしみました。
I ate ice cream.|アイスクリームを たべました。
It was fun.|たのしかったです。
It was delicious.|おいしかったです。
It is cold today.|きょうは さむいです。
It is hot in summer.|なつは あついです。
It is my pencil.|それは わたしの えんぴつです。
This is my friend.|こちらは わたしの ともだちです。
That is a big tree.|あれは おおきな きです。
He is my brother.|かれは わたしの きょうだいです。
She is my teacher.|かのじょは わたしの せんせいです。
He is good at soccer.|かれは サッカーが じょうずです。
She can sing well.|かのじょは うたが じょうずです。
We are good friends.|わたしたちは なかよしです。
They are in the park.|かれらは こうえんに います。
Who is this?|これは だれですか？
What do you want?|なにが ほしいですか？
What sport do you like?|なんの スポーツが すきですか？
What food do you like?|どんな たべものが すきですか？
What color do you like?|なにいろが すきですか？
What subject do you like?|なんの きょうかが すきですか？
When is your birthday?|たんじょうびは いつですか？
My birthday is in May.|わたしの たんじょうびは 5がつです。
Where do you live?|どこに すんでいますか？
How many apples?|りんごは いくつ？
How much is it?|いくらですか？
How is the weather?|てんきは どうですか？
Can you swim?|あなたは およげますか？
Do you have a pet?|ペットを かっていますか？
Are you hungry?|おなかが すいていますか？
Is this your bag?|これは あなたの かばんですか？
Let's go to the park.|こうえんへ いこう。
Let's eat lunch.|おひるを たべよう。
Let's sing a song.|うたを うたおう。
Please help me.|てつだってください。
Please sit down.|すわってください。
Please stand up.|たってください。
Open your textbook.|きょうかしょを ひらいて。
Close the door.|ドアを しめて。
Look at this picture.|この えを みて。
Listen carefully.|よく きいて。
Raise your hand.|てを あげて。
Wash your hands.|てを あらって。
Be careful.|きを つけて。
Do not run here.|ここで はしらないで。
Excuse me.|すみません。
I am sorry.|ごめんなさい。
That is OK.|だいじょうぶです。
You are welcome.|どういたしまして。
Good luck!|がんばって！
Well done!|よくできました！
Me too.|わたしも。
I see.|なるほど。
Here you are.|はい、どうぞ。
Go straight.|まっすぐ いって。
Turn right.|みぎに まがって。
Turn left.|ひだりに まがって。
It is next to the bank.|ぎんこうの となりです。
The library is near the station.|としょかんは えきの ちかくです。
My dream is to be a doctor.|わたしの ゆめは いしゃに なることです。
I want to be a pilot.|パイロットに なりたいです。
I like reading books.|わたしは ほんを よむのが すき。
I like playing outside.|そとで あそぶのが すき。
My favorite food is curry.|すきな たべものは カレーです。
My favorite animal is the koala.|すきな どうぶつは コアラです。
My best memory is the school trip.|いちばんの おもいでは しゅうがくりょこうです。
We had a sports day.|うんどうかいが ありました。
I helped my mother.|おかあさんを てつだいました。
Thank you for the present.|プレゼントを ありがとう。
See you next week.|また らいしゅう。
Have a nice weekend.|よい しゅうまつを。
The cat is under the table.|ねこは テーブルの したに います。
The ball is in the box.|ボールは はこの なかに あります。
The bird is on the roof.|とりは やねの うえに います。
I can see many stars.|ほしが たくさん みえます。
The sun is very big.|たいようは とても おおきい。
Water is important.|みずは たいせつです。
Let's save energy.|エネルギーを たいせつに しよう。
Let's keep our town clean.|まちを きれいに しよう。
` });
