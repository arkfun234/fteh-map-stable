"""Shared carousel markup; no cloud clients or file writes."""
def render_carousel_html(spot_data):
    """統合版のHTMLを生成"""
    html_content = """
<!DOCTYPE html>
<html lang="ja">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>福井観光地画像ギャラリー v2</title>
    <style>
        body {
            font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
            margin: 0;
            padding: 20px;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            min-height: 100vh;
        }
        
        .container {
            max-width: 1600px;
            margin: 0 auto;
        }
        
        h1 {
            text-align: center;
            color: white;
            font-size: 2.5em;
            margin-bottom: 30px;
            text-shadow: 2px 2px 4px rgba(0,0,0,0.3);
        }
        
        .spot-section {
            background: white;
            border-radius: 15px;
            padding: 20px;
            margin-bottom: 30px;
            box-shadow: 0 10px 30px rgba(0,0,0,0.1);
        }
        
        .spot-title {
            font-size: 1.8em;
            color: #333;
            margin-bottom: 20px;
            padding-bottom: 10px;
            border-bottom: 3px solid #667eea;
            display: flex;
            align-items: center;
            justify-content: space-between;
        }
        
        .image-count {
            font-size: 0.6em;
            color: #666;
            background: #f0f0f0;
            padding: 5px 10px;
            border-radius: 20px;
        }
        
        .carousel-wrapper {
            position: relative;
            width: 100%;
            max-width: 1440px;
            margin: 0 auto;
            overflow: hidden;
            background: #f8f8f8;
            border-radius: 10px;
            padding: 10px;
            box-sizing: border-box;
        }
        
        .carousel-container {
            display: flex;
            transition: transform 0.5s ease;
            gap: 15px;
        }
        
        .carousel-item {
            min-width: 450px;
            flex-shrink: 0;
        }
        
        .carousel-item img {
            width: 100%;
            height: 350px;
            object-fit: cover;
            border-radius: 8px;
            box-shadow: 0 4px 8px rgba(0,0,0,0.1);
            transition: transform 0.3s ease;
        }
        
        .carousel-item img:hover {
            transform: scale(1.05);
        }
        
        .image-title {
            text-align: center;
            margin-top: 8px;
            font-size: 0.9em;
            color: #555;
            height: 40px;
            display: flex;
            align-items: center;
            justify-content: center;
            padding: 0 5px;
        }
        
        .carousel-button {
            position: absolute;
            top: 50%;
            transform: translateY(-50%);
            background: rgba(103, 126, 234, 0.9);
            color: white;
            border: none;
            width: 40px;
            height: 40px;
            border-radius: 50%;
            font-size: 20px;
            cursor: pointer;
            z-index: 10;
            transition: background 0.3s ease;
        }
        
        .carousel-button:hover {
            background: rgba(118, 75, 162, 0.9);
        }
        
        .carousel-button.prev {
            left: 10px;
        }
        
        .carousel-button.next {
            right: 10px;
        }
        
        .carousel-button:disabled {
            background: rgba(200, 200, 200, 0.5);
            cursor: not-allowed;
        }
        
        .no-images {
            text-align: center;
            color: #999;
            padding: 40px;
            font-style: italic;
        }
        
        .stats {
            text-align: center;
            color: white;
            margin: 30px 0;
            font-size: 1.2em;
        }
        
        @media (max-width: 768px) {
            .carousel-item {
                min-width: 350px;
            }
            
            .carousel-item img {
                height: 250px;
            }
            
            h1 {
                font-size: 1.8em;
            }
            
            .spot-title {
                font-size: 1.4em;
            }
        }
    </style>
</head>
<body>
    <div class="container">
        <h1>🏯 福井観光地ギャラリー 🗾</h1>
"""
    
    total_images = sum(len(images) for images in spot_data.values())
    html_content += f'<div class="stats">📸 {len(spot_data)}ヶ所の観光地 / 合計{total_images}枚の画像</div>'
    
    for spot_id, (spot_name, images) in enumerate(spot_data.items()):
        html_content += f"""
        <div class="spot-section">
            <div class="spot-title">
                <span>📍 {spot_name}</span>
                <span class="image-count">{len(images)}枚</span>
            </div>
        """
        
        if images:
            html_content += f"""
            <div class="carousel-wrapper">
                <button class="carousel-button prev" onclick="moveCarousel({spot_id}, -1)" id="prev-{spot_id}">‹</button>
                <button class="carousel-button next" onclick="moveCarousel({spot_id}, 1)" id="next-{spot_id}">›</button>
                <div class="carousel-container" id="carousel-{spot_id}">
            """
            
            for img in images:
                html_content += f"""
                    <div class="carousel-item">
                        <img src="{img['url']}" alt="{img.get('title', spot_name)}" 
                             loading="lazy" onerror="this.style.display='none'">
                        <div class="image-title">{img.get('title', '')}</div>
                    </div>
                """
            
            html_content += """
                </div>
            </div>
            """
        else:
            html_content += '<div class="no-images">画像がありません</div>'
        
        html_content += '</div>'
    
    html_content += """
    </div>
    
    <script>
        const carouselPositions = {};

        function initializeCarousels() {
            const spotSections = document.querySelectorAll('.spot-section');
            spotSections.forEach((section, index) => {
                carouselPositions[index] = 0;
                updateCarouselButtons(index);
            });
        }

        function moveCarousel(spotId, direction) {
            const carousel = document.getElementById(`carousel-${spotId}`);
            const items = carousel.querySelectorAll('.carousel-item');
            const totalItems = items.length;

            // 1枚ずつ移動
            const itemWidth = 465; // 450px width + 15px gap

            // 現在の位置を更新
            carouselPositions[spotId] += direction;

            // 最小値は0
            if (carouselPositions[spotId] < 0) {
                carouselPositions[spotId] = 0;
            }

            // 最大値は最後の画像が左端に来る位置
            const maxPosition = totalItems - 1;
            if (carouselPositions[spotId] > maxPosition) {
                carouselPositions[spotId] = maxPosition;
            }

            // 移動を適用（シンプルに位置×幅）
            const offset = -carouselPositions[spotId] * itemWidth;
            carousel.style.transform = `translateX(${offset}px)`;

            updateCarouselButtons(spotId);
        }

        function updateCarouselButtons(spotId) {
            const carousel = document.getElementById(`carousel-${spotId}`);
            if (!carousel) return;

            const items = carousel.querySelectorAll('.carousel-item');
            const totalItems = items.length;

            const prevButton = document.getElementById(`prev-${spotId}`);
            const nextButton = document.getElementById(`next-${spotId}`);

            // 前へボタン: 最初の画像なら無効化
            if (prevButton) {
                prevButton.disabled = (carouselPositions[spotId] === 0);
            }

            // 次へボタン: 最後の画像なら無効化
            if (nextButton) {
                nextButton.disabled = (carouselPositions[spotId] >= totalItems - 1);
            }

            // 画像が1枚しかない場合は両方無効化
            if (totalItems <= 1) {
                if (prevButton) prevButton.disabled = true;
                if (nextButton) nextButton.disabled = true;
            }
        }
        
        // ページ読み込み時に初期化
        window.addEventListener('load', initializeCarousels);
        
        // ウィンドウリサイズ時の処理
        window.addEventListener('resize', () => {
            Object.keys(carouselPositions).forEach(spotId => {
                updateCarouselButtons(parseInt(spotId));
            });
        });
    </script>
</body>
</html>
"""
    
    return html_content
